from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.message import Message
from textual.reactive import reactive
from textual.widget import Widget
from textual.widgets import Button, Input


class Progress(Widget):
    """Done out of total. Attributes down: the app sets both reactives."""

    DEFAULT_CSS = """
    Progress {
        width: auto;
        height: 1;
        padding: 0 1;
        color: $text-muted;
        &.-complete { color: $text-success; }
    }
    """

    done: reactive[int] = reactive(0)
    total: reactive[int] = reactive(0, layout=True)

    def render(self) -> str:
        return f"{self.done}/{self.total} done"

    def watch_done(self) -> None:
        self.set_class(self.total > 0 and self.done == self.total, "-complete")

    def watch_total(self) -> None:
        self.watch_done()


class FilterBar(Horizontal):
    """An input and a clear button. Messages up: the parent hears `FilterBar.Changed`."""

    DEFAULT_CSS = """
    FilterBar {
        height: auto;
        Input { width: 1fr; }
        Button { min-width: 9; }
    }
    """

    class Changed(Message):
        def __init__(self, query: str) -> None:
            super().__init__()
            self.query = query

    def compose(self) -> ComposeResult:
        yield Input(placeholder="Filter tasks (/)", id="filter", compact=True)
        yield Button("Clear", id="clear", compact=True)

    @on(Input.Changed, "#filter")
    def _relay(self, event: Input.Changed) -> None:
        event.stop()
        self.post_message(self.Changed(event.value))

    @on(Button.Pressed, "#clear")
    def clear(self) -> None:
        self.query_one("#filter", Input).value = ""
