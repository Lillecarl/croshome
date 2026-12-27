from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import anyio
import pytest

from plugd.store import Store, stamp

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.anyio


def _rows_on_disk(path: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(path) as db:
        return db.execute("SELECT n FROM t ORDER BY n").fetchall()


async def test_writes_reach_disk_only_at_a_flush(tmp_path: Path) -> None:
    store = Store(tmp_path / "s.sqlite", flush_interval=3600)
    async with anyio.create_task_group() as tg:
        await tg.start(store.run)
        await store.execute("CREATE TABLE t (n INTEGER)")
        store.write("INSERT INTO t VALUES (?)", (1,))
        store.write("INSERT INTO t VALUES (?)", (2,))
        assert _rows_on_disk(store.path) == []
        assert await store.query("SELECT n FROM t ORDER BY n") == [(1,), (2,)]
        assert _rows_on_disk(store.path) == [(1,), (2,)]
        assert await store.query("PRAGMA journal_mode") == [("wal",)]
        tg.cancel_scope.cancel()


async def test_a_full_queue_flushes_without_waiting_for_the_interval(tmp_path: Path) -> None:
    store = Store(tmp_path / "s.sqlite", flush_interval=3600, max_pending=3)
    async with anyio.create_task_group() as tg:
        await tg.start(store.run)
        await store.execute("CREATE TABLE t (n INTEGER)")
        for n in range(3):
            store.write("INSERT INTO t VALUES (?)", (n,))
        with anyio.fail_after(5):
            while not _rows_on_disk(store.path):  # noqa: ASYNC110
                # The flush runs in a worker thread with no event to await here.
                await anyio.sleep(0.01)
        tg.cancel_scope.cancel()


async def test_cancelling_the_store_flushes_the_queue(tmp_path: Path) -> None:
    store = Store(tmp_path / "s.sqlite", flush_interval=3600)
    async with anyio.create_task_group() as tg:
        await tg.start(store.run)
        await store.execute("CREATE TABLE t (n INTEGER)")
        store.write("INSERT INTO t VALUES (?)", (7,))
        tg.cancel_scope.cancel()
    assert _rows_on_disk(store.path) == [(7,)]


async def test_one_bad_statement_loses_only_itself(tmp_path: Path) -> None:
    store = Store(tmp_path / "s.sqlite", flush_interval=3600)
    async with anyio.create_task_group() as tg:
        await tg.start(store.run)
        await store.execute("CREATE TABLE t (n INTEGER)")
        store.write("INSERT INTO t VALUES (?)", (1,))
        store.write("INSERT INTO missing VALUES (?)", (2,))
        store.write("INSERT INTO t VALUES (?)", (3,))
        assert await store.query("SELECT n FROM t ORDER BY n") == [(1,), (3,)]
        tg.cancel_scope.cancel()


def test_stamps_order_within_a_boot() -> None:
    first, second = stamp(), stamp()
    assert first.boot_id == second.boot_id
    assert second.boottime_ns >= first.boottime_ns
