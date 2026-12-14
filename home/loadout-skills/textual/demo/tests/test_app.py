from __future__ import annotations

import anyio
import pytest
from textual.message import Message
from textual.pilot import Pilot
from textual.widgets import DataTable, Footer, Header, Label

from taskboard.app import TaskBoard
from taskboard.screens import AddTask
from taskboard.source import MemorySource
from taskboard.widgets import FilterBar, Progress

pytestmark = pytest.mark.anyio


async def settle(pilot: Pilot[None]) -> None:
    """Let workers finish, then let the messages they posted run."""
    await pilot.app.workers.wait_for_complete()
    await pilot.pause()


def rows(app: TaskBoard) -> list[str]:
    table: DataTable[str] = app.query_one("#tasks", DataTable)
    return [str(table.get_row_at(i)[1]) for i in range(table.row_count)]


async def test_loads_on_mount(source: MemorySource) -> None:
    app = TaskBoard(source)
    async with app.run_test() as pilot:
        await settle(pilot)
        assert rows(app) == ["Write the skill", "Test the demo", "Ship it"]
        assert app.query_one(Progress).render() == "1/3 done"


async def test_nothing_hides_under_header_or_footer(source: MemorySource) -> None:
    # Docking two widgets to one edge overlaps them; state checks cannot see that.
    app = TaskBoard(source)
    async with app.run_test(size=(60, 14)) as pilot:
        await settle(pilot)
        header, footer = app.query_one(Header).region, app.query_one(Footer).region
        for widget in (app.query_one(FilterBar), app.query_one(Progress)):
            assert widget.region.area > 0
            assert not widget.region.overlaps(header)
            assert not widget.region.overlaps(footer)


async def test_add_through_the_dialog(source: MemorySource) -> None:
    app = TaskBoard(source)
    async with app.run_test() as pilot:
        await settle(pilot)
        await pilot.press("a")
        assert isinstance(app.screen, AddTask)
        await pilot.press(*"milk", "enter")
        await settle(pilot)
        assert not isinstance(app.screen, AddTask)
        assert rows(app)[-1] == "milk"
        assert source.saves == 1
        assert source.tasks[-1].title == "milk"


async def test_empty_title_keeps_the_dialog_open(source: MemorySource) -> None:
    app = TaskBoard(source)
    async with app.run_test() as pilot:
        await settle(pilot)
        await pilot.press("a", "enter")
        assert isinstance(app.screen, AddTask)
        assert "required" in str(app.screen.query_one("#error", Label).content)
        await pilot.press("escape")
        assert not isinstance(app.screen, AddTask)
        assert source.saves == 0


async def test_space_toggles_the_selected_row(source: MemorySource) -> None:
    app = TaskBoard(source)
    async with app.run_test() as pilot:
        await settle(pilot)
        await pilot.press("space")
        await settle(pilot)
        assert source.tasks[0].done
        assert app.query_one(Progress).render() == "2/3 done"


async def test_delete_keeps_the_cursor_in_range(source: MemorySource) -> None:
    app = TaskBoard(source)
    async with app.run_test() as pilot:
        await settle(pilot)
        await pilot.press("down", "down", "d")
        await settle(pilot)
        assert rows(app) == ["Write the skill", "Test the demo"]
        assert app.query_one("#tasks", DataTable).cursor_row == 1


async def test_filter_bar_sends_changed_up(source: MemorySource) -> None:
    seen: list[Message] = []
    app = TaskBoard(source)
    async with app.run_test(message_hook=seen.append) as pilot:
        await settle(pilot)
        await pilot.press("slash", *"ship")
        await pilot.pause()
        assert rows(app) == ["Ship it"]
        assert [m.query for m in seen if isinstance(m, FilterBar.Changed)][-1] == "ship"
        await pilot.click("#clear")
        await pilot.pause()
        assert len(rows(app)) == 3


async def test_table_keeps_focus_through_a_slow_load() -> None:
    # A loading widget cannot hold focus; an instant fake hides that.
    gate = anyio.Event()
    app = TaskBoard(MemorySource(gate=gate))
    async with app.run_test() as pilot:
        table = app.query_one("#tasks", DataTable)
        await pilot.pause()
        assert table.loading
        gate.set()
        await settle(pilot)
        assert app.focused is table
        await pilot.press("a")
        assert isinstance(app.screen, AddTask)


async def test_row_actions_disabled_on_an_empty_table() -> None:
    app = TaskBoard(MemorySource())
    async with app.run_test() as pilot:
        await settle(pilot)
        assert app.check_action("toggle_done", ()) is None
        await pilot.press("space", "d")
        assert rows(app) == []


async def test_load_failure_notifies_and_keeps_running() -> None:
    app = TaskBoard(MemorySource(fail=True))
    async with app.run_test() as pilot:
        await settle(pilot)
        # No public reader; Textual's own tests read this too. Recorded even
        # without run_test(notifications=True), which only draws the toasts.
        assert [n.message for n in app._notifications] == ["source unavailable"]
        assert app.is_running
