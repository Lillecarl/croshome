from __future__ import annotations

from typing import TYPE_CHECKING

from playlist_archiver.state import EntryState, Known, RunCounts, State, wants_attempt

if TYPE_CHECKING:
    from pathlib import Path


def test_wants_attempt() -> None:
    assert wants_attempt(None, 3)
    assert wants_attempt(Known(EntryState.FAILED, 2), 3)
    assert not wants_attempt(Known(EntryState.FAILED, 3), 3)
    assert not wants_attempt(Known(EntryState.DONE, 1), 3)
    assert not wants_attempt(Known(EntryState.SKIPPED, 0), 3)


def test_failures_count_up_then_done(tmp_path: Path) -> None:
    state = State(tmp_path / "state.db")
    state.record("p", "1", "u", EntryState.FAILED, error="boom")
    state.record("p", "1", "u", EntryState.FAILED, error="boom again")
    assert state.known("p") == {"1": Known(EntryState.FAILED, 2)}
    assert state.failures()[0]["error"] == "boom again"

    state.record("p", "1", "u", EntryState.DONE, title="T", path="/x/T.m4a")
    assert state.known("p") == {"1": Known(EntryState.DONE, 3)}
    assert state.failures() == []
    state.close()


def test_skip_is_not_an_attempt(tmp_path: Path) -> None:
    state = State(tmp_path / "state.db")
    state.record("p", "2", "u", EntryState.SKIPPED, title="a set")
    assert state.known("p") == {"2": Known(EntryState.SKIPPED, 0)}
    state.close()


def test_summary_and_runs(tmp_path: Path) -> None:
    state = State(tmp_path / "state.db")
    state.record("a", "1", "u", EntryState.DONE)
    state.record("a", "2", "u", EntryState.DONE)
    state.record("b", "3", "u", EntryState.FAILED)
    run = state.start_run("a")
    state.finish_run(run, RunCounts(downloaded=2))
    assert state.summary() == {"a": {"done": 2}, "b": {"failed": 1}}
    assert state.db.execute("SELECT downloaded FROM run WHERE id = ?", (run,)).fetchone() == (2,)
    state.close()


def test_state_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    State(path).record("p", "1", "u", EntryState.DONE)
    assert State(path).known("p") == {"1": Known(EntryState.DONE, 1)}
