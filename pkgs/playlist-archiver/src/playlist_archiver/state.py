"""What has been archived, in SQLite: one row per entry and one per run."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from pathlib import Path


class EntryState(StrEnum):
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS entry (
    playlist TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT,
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    path TEXT,
    first_seen TEXT NOT NULL,
    updated TEXT NOT NULL,
    PRIMARY KEY (playlist, entry_id)
);
CREATE TABLE IF NOT EXISTS run (
    id INTEGER PRIMARY KEY,
    playlist TEXT NOT NULL,
    started TEXT NOT NULL,
    finished TEXT,
    downloaded INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass(frozen=True, slots=True)
class Known:
    state: EntryState
    attempts: int


@dataclass(frozen=True, slots=True)
class RunCounts:
    downloaded: int = 0
    failed: int = 0
    skipped: int = 0


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def wants_attempt(known: Known | None, max_attempts: int) -> bool:
    """Whether an entry is still worth a try: new, or failed fewer than *max_attempts* times."""
    if known is None:
        return True
    return known.state is EntryState.FAILED and known.attempts < max_attempts


class State:
    def __init__(self, path: Path) -> None:
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def known(self, playlist: str) -> dict[str, Known]:
        rows = self.db.execute("SELECT entry_id, state, attempts FROM entry WHERE playlist = ?", (playlist,))
        return {entry_id: Known(EntryState(state), attempts) for entry_id, state, attempts in rows}

    def record(
        self,
        playlist: str,
        entry_id: str,
        url: str,
        state: EntryState,
        *,
        title: str | None = None,
        error: str | None = None,
        path: str | None = None,
    ) -> None:
        stamp = now()
        attempted = 1 if state is not EntryState.SKIPPED else 0
        with self.db:
            self.db.execute(
                """
                INSERT INTO entry (playlist, entry_id, url, title, state, attempts, error, path, first_seen, updated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (playlist, entry_id) DO UPDATE SET
                    url = excluded.url,
                    title = coalesce(excluded.title, title),
                    state = excluded.state,
                    attempts = attempts + excluded.attempts,
                    error = excluded.error,
                    path = coalesce(excluded.path, path),
                    updated = excluded.updated
                """,
                (playlist, entry_id, url, title, state, attempted, error, path, stamp, stamp),
            )

    def start_run(self, playlist: str) -> int:
        with self.db:
            cursor = self.db.execute("INSERT INTO run (playlist, started) VALUES (?, ?)", (playlist, now()))
        if cursor.lastrowid is None:
            raise RuntimeError("SQLite returned no row id for the new run")
        return cursor.lastrowid

    def finish_run(self, run_id: int, counts: RunCounts) -> None:
        with self.db:
            self.db.execute(
                "UPDATE run SET finished = ?, downloaded = ?, failed = ?, skipped = ? WHERE id = ?",
                (now(), counts.downloaded, counts.failed, counts.skipped, run_id),
            )

    def summary(self) -> dict[str, dict[str, int]]:
        """Entries per state, per playlist."""
        result: dict[str, dict[str, int]] = {}
        for playlist, state, count in self.db.execute(
            "SELECT playlist, state, count(*) FROM entry GROUP BY playlist, state ORDER BY playlist, state"
        ):
            result.setdefault(playlist, {})[state] = count
        return result

    def failures(self, playlist: str | None = None) -> list[dict[str, str | int | None]]:
        query = "SELECT playlist, entry_id, title, attempts, error, updated FROM entry WHERE state = ?"
        params: list[str] = [EntryState.FAILED]
        if playlist is not None:
            query += " AND playlist = ?"
            params.append(playlist)
        columns = ("playlist", "entry_id", "title", "attempts", "error", "updated")
        return [dict(zip(columns, row, strict=True)) for row in self.db.execute(query + " ORDER BY updated", params)]
