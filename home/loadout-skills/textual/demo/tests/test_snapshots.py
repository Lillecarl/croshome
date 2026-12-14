"""SVG snapshots. Sync tests: snap_compare runs the app on its own event loop.

Update after a deliberate visual change, and read the report before committing:
pytest --snapshot-update tests/test_snapshots.py
"""

from __future__ import annotations

from collections.abc import Callable

from textual.pilot import Pilot

from taskboard.app import TaskBoard
from taskboard.source import MemorySource

# pytest-textual-snapshot ships no type hints for its fixture.
SnapCompare = Callable[..., bool]
SIZE = (60, 14)


def test_board(snap_compare: SnapCompare, source: MemorySource) -> None:
    assert snap_compare(TaskBoard(source), terminal_size=SIZE)


def test_add_dialog(snap_compare: SnapCompare, source: MemorySource) -> None:
    assert snap_compare(TaskBoard(source), press=["a", *"milk"], terminal_size=SIZE)


def test_filtered_after_toggle(snap_compare: SnapCompare, source: MemorySource) -> None:
    async def run_before(pilot: Pilot[None]) -> None:
        await pilot.app.workers.wait_for_complete()
        await pilot.press("space", "slash", *"the")

    assert snap_compare(TaskBoard(source), run_before=run_before, terminal_size=SIZE)
