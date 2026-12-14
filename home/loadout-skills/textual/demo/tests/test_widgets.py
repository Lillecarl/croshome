"""Each reusable widget tested alone, in a minimal host app."""

from __future__ import annotations

import pytest
from textual.app import App, ComposeResult
from textual.message import Message

from taskboard.widgets import FilterBar, Progress

pytestmark = pytest.mark.anyio


class Host(App[None]):
    def compose(self) -> ComposeResult:
        yield FilterBar()
        yield Progress()


async def test_filter_bar_reports_typing_and_clear() -> None:
    seen: list[Message] = []
    async with Host().run_test(message_hook=seen.append) as pilot:
        await pilot.press("x")  # the screen focuses the first focusable widget: the input
        await pilot.click("#clear")
        await pilot.pause()
        # The hook sees a message once per node it bubbles through: dedupe by identity.
        changes = {id(m): m for m in seen if isinstance(m, FilterBar.Changed)}
        assert [m.query for m in changes.values()] == ["x", ""]


async def test_progress_marks_completion() -> None:
    app = Host()
    async with app.run_test() as pilot:
        progress = app.query_one(Progress)
        progress.total, progress.done = 2, 2
        await pilot.pause()
        assert progress.render() == "2/2 done"
        assert progress.has_class("-complete")
        progress.done = 1
        await pilot.pause()
        assert not progress.has_class("-complete")
