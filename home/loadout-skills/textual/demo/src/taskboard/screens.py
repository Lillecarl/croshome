from __future__ import annotations

from typing import ClassVar

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.validation import Length
from textual.widgets import Button, Input, Label


class AddTask(ModalScreen[str | None]):
    """Ask for a title. Dismisses with the title, or None when cancelled."""

    DEFAULT_CSS = """
    AddTask {
        align: center middle;
        #dialog {
            width: 50;
            height: auto;
            padding: 1 2;
            border: thick $primary;
            background: $surface;
        }
        #buttons { height: auto; align-horizontal: right; margin-top: 1; }
        #error { color: $text-error; height: auto; }
    }
    """

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]
    # A screen without its own AUTO_FOCUS uses the App's ("#tasks"), which
    # matches nothing here.
    AUTO_FOCUS = "#title"

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label("New task")
            yield Input(
                placeholder="Title",
                id="title",
                validators=[Length(minimum=1, failure_description="A title is required.")],
            )
            yield Label("", id="error")
            with Horizontal(id="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Add", id="add", variant="primary")

    @on(Input.Submitted, "#title")
    @on(Button.Pressed, "#add")
    def submit(self) -> None:
        title = self.query_one("#title", Input)
        result = title.validate(title.value.strip())
        if result is not None and not result.is_valid:
            self.query_one("#error", Label).update(" ".join(result.failure_descriptions))
            return
        self.dismiss(title.value.strip())

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)
