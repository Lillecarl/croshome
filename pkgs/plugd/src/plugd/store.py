from __future__ import annotations

import logging
import sqlite3
import time
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Final

import anyio

if TYPE_CHECKING:
    from collections.abc import Sequence

    from anyio.abc import TaskStatus

BOOT_ID: Final = Path("/proc/sys/kernel/random/boot_id")

log = logging.getLogger("plugd.store")

type Params = Sequence[object]  # sqlite3 binds any of its own types; it checks them itself


@dataclass(frozen=True, slots=True)
class Stamp:
    """When something happened, in a form that survives a wall-clock jump.

    The phone has no battery-backed clock: it boots at the last saved time and
    NTP moves it later. Order rows by ``(boot_id, boottime_ns)``; ``wall_ns``
    is only what the clock said.
    """

    boot_id: str
    boottime_ns: int
    wall_ns: int


@cache
def _boot_id() -> str:
    return BOOT_ID.read_text().strip()


def stamp() -> Stamp:
    return Stamp(_boot_id(), time.clock_gettime_ns(time.CLOCK_BOOTTIME), time.time_ns())


class Store:
    """The instance's SQLite database, shared by its plugins.

    :meth:`write` only queues. The core writes the queue in one transaction
    when *flush_interval* passes or *max_pending* statements wait, so the
    flash sees one sync per batch, not one per sample. Each plugin names its
    tables after itself.
    """

    def __init__(self, path: Path, *, flush_interval: float = 60.0, max_pending: int = 500) -> None:
        self.path = path
        self._interval = flush_interval
        self._max_pending = max_pending
        self._pending: list[tuple[str, Params]] = []
        self._full = anyio.Event()
        self._lock = anyio.Lock()
        self._db: sqlite3.Connection | None = None

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        return db

    async def run(self, *, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED) -> None:
        self._db = await anyio.to_thread.run_sync(self._open)
        try:
            task_status.started()
            while True:
                # A timed flush bounds how much a crash loses; the full event
                # bounds memory. Neither has a notification of its own.
                with anyio.move_on_after(self._interval):
                    await self._full.wait()
                await self.flush()
        finally:
            with anyio.CancelScope(shield=True):
                await self.flush()
                db, self._db = self._db, None
                await anyio.to_thread.run_sync(db.close)

    def _connection(self) -> sqlite3.Connection:
        if self._db is None:
            raise RuntimeError("the store is not open")
        return self._db

    def write(self, sql: str, params: Params = ()) -> None:
        """Queue one statement for the next flush."""
        self._pending.append((sql, params))
        if len(self._pending) >= self._max_pending:
            self._full.set()

    async def flush(self) -> None:
        async with self._lock:
            batch, self._pending = self._pending, []
            # run() may wait on the old event: wake it so it waits on the new one.
            full, self._full = self._full, anyio.Event()
            full.set()
            if not batch:
                return
            db = self._connection()

            def commit() -> None:
                db.execute("BEGIN")
                try:
                    for sql, params in batch:
                        db.execute(sql, params)
                except sqlite3.Error:
                    db.execute("ROLLBACK")
                else:
                    db.execute("COMMIT")
                    return
                # One plugin's bad statement must not lose the others' rows:
                # replay one by one and drop only what fails.
                for sql, params in batch:
                    try:
                        db.execute(sql, params)
                    except sqlite3.Error:
                        log.exception("store: dropped %r", sql)

            # The batch has left the queue: a cancel before the thread starts
            # would drop it, so the commit runs to its end.
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(commit)

    async def execute(self, sql: str, params: Params = ()) -> None:
        """Run *sql* now, after the queue: for schema changes."""
        await self.flush()
        db = self._connection()
        async with self._lock:
            await anyio.to_thread.run_sync(db.execute, sql, params)

    async def query(self, sql: str, params: Params = ()) -> list[tuple[object, ...]]:
        """Rows of *sql*, after the queue has reached the database."""
        await self.flush()
        db = self._connection()
        async with self._lock:
            return await anyio.to_thread.run_sync(lambda: db.execute(sql, params).fetchall())
