from __future__ import annotations

from typing import ClassVar

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.reactive import var
from textual.theme import Theme
from textual.widgets import DataTable, Footer, Header

from . import model
from .model import Task
from .screens import AddTask
from .source import SourceError, TaskSource
from .widgets import FilterBar, Progress

THEME = Theme(
    name="taskboard",
    primary="#88C0D0",
    secondary="#81A1C1",
    accent="#B48EAD",
    foreground="#D8DEE9",
    background="#2E3440",
    surface="#3B4252",
    panel="#434C5E",
    success="#A3BE8C",
    warning="#EBCB8B",
    error="#BF616A",
    dark=True,
)

# Actions that need a selected row; check_action disables them on an empty table.
ROW_ACTIONS = frozenset({"toggle_done", "delete"})


class TaskBoard(App[None]):
    CSS_PATH = "app.tcss"
    TITLE = "Task board"
    # Not the default "*": that picks the filter input, first in DOM order.
    # Every screen without its own AUTO_FOCUS inherits this one.
    AUTO_FOCUS = "#tasks"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("a", "add", "Add"),
        Binding("space", "toggle_done", "Done"),
        Binding("d", "delete", "Delete"),
        Binding("ctrl+r", "reload", "Reload"),
        Binding("slash", "focus('filter')", "Filter", show=False),
    ]

    # Immutable tuples: assigning a new one is the change Textual can see.
    # init=False because the watchers query widgets that compose() has not made yet.
    # Not `query`: a reactive of that name replaces DOMNode.query().
    tasks: var[tuple[Task, ...]] = var((), init=False)
    filter_text: var[str] = var("", init=False)

    def __init__(self, source: TaskSource) -> None:
        super().__init__()
        self.source = source

    def compose(self) -> ComposeResult:
        yield Header()
        yield FilterBar()
        table: DataTable[str] = DataTable(id="tasks", cursor_type="row", zebra_stripes=True)
        yield table
        with Horizontal(id="status"):
            yield Progress()
        yield Footer()

    def on_mount(self) -> None:
        self.register_theme(THEME)
        self.theme = THEME.name
        table = self.query_one("#tasks", DataTable)
        table.add_column("", key="done", width=3)
        table.add_column("Task", key="title")
        self.load()

    @work(exclusive=True, group="load")
    async def load(self) -> None:
        table = self.query_one("#tasks", DataTable)
        table.loading = True
        try:
            self.tasks = await self.source.load()
        except SourceError as error:
            self.notify(str(error), title="Load failed", severity="error")
        finally:
            table.loading = False
            # A loading widget cannot take focus, so a focus request made while
            # it loads is dropped. In a real terminal that left the filter focused.
            if self.focused is None:
                table.focus()

    @work(exclusive=True, group="save")
    async def save(self, tasks: tuple[Task, ...]) -> None:
        try:
            await self.source.save(tasks)
        except SourceError as error:
            self.notify(str(error), title="Save failed", severity="error")

    def commit(self, tasks: tuple[Task, ...]) -> None:
        self.tasks = tasks
        self.save(tasks)

    def watch_tasks(self) -> None:
        self.render_table()

    def watch_filter_text(self) -> None:
        self.render_table()

    def render_table(self) -> None:
        table: DataTable[str] = self.query_one("#tasks", DataTable)
        row = table.cursor_row
        table.clear()
        for task in model.matching(self.tasks, self.filter_text):
            table.add_row("✓" if task.done else "·", task.title, key=str(task.id))
        if table.row_count:
            table.move_cursor(row=min(row, table.row_count - 1))
        progress = self.query_one(Progress)
        progress.total = len(self.tasks)
        progress.done = sum(t.done for t in self.tasks)
        self.refresh_bindings()

    def selected_id(self) -> int | None:
        table = self.query_one("#tasks", DataTable)
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return None if key is None else int(key)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # None shows the binding disabled; False would hide it. Before compose
        # finishes there is no table yet.
        if action in ROW_ACTIONS:
            table = self.query_one_optional("#tasks", DataTable)
            if table is None or not table.row_count:
                return None
        return True

    def action_add(self) -> None:
        self.push_screen(AddTask(), self.added)

    def added(self, title: str | None) -> None:
        if title:
            self.commit(model.add(self.tasks, title))

    # Not action_toggle: DOMNode already has that action, with another signature.
    @on(DataTable.RowSelected)
    def action_toggle_done(self) -> None:
        if (task_id := self.selected_id()) is not None:
            self.commit(model.toggle(self.tasks, task_id))

    def action_delete(self) -> None:
        if (task_id := self.selected_id()) is not None:
            self.commit(model.remove(self.tasks, task_id))

    def action_reload(self) -> None:
        self.load()

    @on(FilterBar.Changed)
    def apply_filter(self, event: FilterBar.Changed) -> None:
        self.filter_text = event.query
