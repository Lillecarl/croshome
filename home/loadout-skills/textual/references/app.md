# App structure

Upstream: `docs/guide/{app,events,actions,input,reactivity,screens,workers,command_palette}.md`.

## App

```python
class MyApp(App[int | None]):          # type of app.run()'s return, via self.exit(value)
    CSS_PATH = "app.tcss"              # relative to this module's file; list allowed
    TITLE = "..."; SUB_TITLE = "..."
    BINDINGS: ClassVar[list[BindingType]] = [Binding("q", "quit", "Quit")]

    def __init__(self, source: Source) -> None:   # dependencies in, so tests pass fakes
        super().__init__()
        self.source = source

    def compose(self) -> ComposeResult: ...       # yield widgets; `with Container():` nests
    def on_mount(self) -> None: ...               # DOM exists: query, focus, start workers
```

- `if __name__ == "__main__": MyApp(...).run()` guard, or a `main()` entry point; tests import without running.
- `run(inline=True)`: render under the prompt, no alternate screen (not on Windows). `mouse=False` disables mouse.
- `self.exit(result, return_code=N)`; `with self.suspend():` hands the terminal to a subprocess (editor).
- `mount(*widgets)` returns an awaitable; `await` it before querying what it mounted. `remove()` likewise.
- Query: `query_one("#id", Type)` (raises `NoMatches`/`WrongType`), `query_one_optional`, `query_exactly_one`, `query(Type).filter(".cls")`, results support `.set_class`, `.remove()`, `.focus()` in bulk. Queries search descendants of the node called on; `self.screen.query` when the widget may be on another screen.

## Events and messages

- Handler by name: `on_<namespace>_<message>` (`Input.Changed` -> `on_input_changed`; check with `Input.Changed.handler_name`).
- Prefer `@on(Input.Changed, "#filter")`: CSS selector against the message's control. Several `@on` match -> all run, in definition order, then the named handler.
- Messages bubble to ancestors. `event.stop()` ends bubbling (use when a compound widget converts a child's message into its own). `event.prevent_default()` skips base-class handlers -- rarely right.
- Custom message: nested `class Changed(Message)` inside the widget; handler name derives from both class names (`FilterBar.Changed` -> `on_filter_bar_changed`). Set `control` (property returning the sending widget) if `@on` selectors should match it.
- `with self.prevent(Input.Changed): input.value = x` sets without echoing the message back.
- Each widget has its own message queue: a handler that awaits blocks only that widget, but it does block it.
- Timers: `set_interval(sec, cb)`, `set_timer(sec, cb)`, `call_later(cb)`, `call_after_refresh(cb)`.

## Bindings and actions

- `Binding(key, action, description, show=True, priority=False, key_display=None, id=None)`. Keys: `textual keys` (textual-dev) prints names; comma lists: `"r,t"`.
- Resolution: focused widget, then up through ancestors to the App. `priority=True` checks first (global hot-keys; cannot be overridden by widgets).
- Action strings are tiny calls: `"set_color('red')"`, namespaced `app.`, `screen.`, `focused.`. Also usable in markup links: `[@click=app.bell]Ring[/]`.
- `action_<name>` may be async. Do not reuse built-in action names (SKILL.md traps).
- `check_action(action, parameters)`: `True` run+show, `None` show dimmed+block, `False` hide+block. Re-evaluated on `refresh_bindings()` or after a reactive declared with `bindings=True` changes.
- Prefer bindings + actions over `on_key`; `key_<name>` methods are for experiments.

## Reactivity

```python
count: reactive[int] = reactive(0)                 # refresh on change
items: var[tuple[Item, ...]] = var(())             # no refresh; watchers still run
width_driven: reactive[str] = reactive("", layout=True)   # size depends on it
cls_flag = reactive(False, toggle_class="-active") # toggles a CSS class
```

- Superpowers in order: `compute_x()` (cached, recomputed when *any* reactive changes -- keep cheap) -> `validate_x(v) -> v` -> `watch_x(old, new)` (or one/zero args; may be async).
- Watchers fire only on change (`always_update=True` to fire on equal values). `init=True` (default for `reactive`/`var`) calls the watcher once at mount -- turn off with `init=False` when it needs widgets not yet composed.
- `set_reactive(Cls.attr, value)`: set without watchers (constructors). `mutate_reactive(Cls.attr)` after mutating a collection in place.
- `recompose=True`: change rebuilds `compose()` children. Simple, but stateful children reset and held references go stale.
- `child.data_bind(Parent.attr)` or `data_bind(child_attr=Parent.attr)`: one-way parent -> child sync. Bind in compose: `yield Clock().data_bind(App.time)`.
- `self.watch(other, "attr", callback)`: watch another node's reactive.

## Screens

- `push_screen(screen, callback)`, `pop_screen()`, `switch_screen()`; stack never empties (`ScreenStackError`).
- `ModalScreen[T]` + `self.dismiss(value)`; callback gets `T`. `await self.push_screen_wait(screen)` returns the value but only inside a worker (`@work` on the caller).
- Named screens: `SCREENS = {"help": HelpScreen}` (class or callable; instance is created lazily and kept). `install_screen`/`uninstall_screen`.
- Modes: `MODES = {"dashboard": DashboardScreen, ...}`, `DEFAULT_MODE`, `switch_mode(name)`: independent stacks (tabs-like top-level areas).
- `AUTO_FOCUS` (a selector) picks the widget focused when a screen appears. Screen default `None` means use `App.AUTO_FOCUS` (default `"*"`, the first focusable in DOM order). Set it on every screen you write, modals included.
- A screen's `DEFAULT_CSS`/`CSS`; modal backdrop via `background: $background 60%` on the screen (alpha shows the screen below; only the top screen gets input).
- Screen events: `on_screen_resume`, `on_screen_suspend` -- refresh data when a screen comes back.

## Workers

```python
@work(exclusive=True, group="search")      # async: runs as a task on the node
async def search(self, text: str) -> None:
    results = await self.client.search(text)
    self.results = results                  # safe: same thread

@work(thread=True, exclusive=True)          # sync library: a thread
def fetch(self, url: str) -> None:
    data = blocking_get(url)
    if not get_current_worker().is_cancelled:
        self.app.call_from_thread(self.show, data)
```

- Calling the decorated method returns a `Worker` immediately. `exclusive=True` cancels earlier workers of the same group on that node.
- Workers belong to the node that started them; removing the widget or popping the screen cancels them.
- Exceptions exit the app unless `exit_on_error=False`; then handle `on_worker_state_changed` (`event.state`, `event.worker.error`). Prefer catching expected errors inside and `notify`.
- `widget.loading = True` shows a loading indicator over that widget while work runs.
- `app.workers.wait_for_complete()` in tests (testing reference).

## Feedback and commands

- `self.notify(message, title=, severity="information"|"warning"|"error", timeout=)`: toasts.
- Tooltips: `widget.tooltip = "..."`; never the only place for essential info.
- Command palette (`ctrl+p`): `COMMANDS = App.COMMANDS | {MyProvider}`; a `Provider` implements `async search(query) -> Hits` (yield `Hit(score, highlighted, callback, help=)`, use `self.matcher(query)`) and optional `discover()`. Errors in providers are logged, not fatal. Simple app-level entries: override `get_system_commands(screen)` and yield `SystemCommand(title, help, callback)`.
- Themes: `register_theme(Theme(...))`, `self.theme = name` (styling reference).

## Running and debugging

- `textual run --dev app.py` + `textual console` (package `textual-dev`, in nixpkgs as `python3Packages.textual-dev`): live CSS reload and `self.log(...)` / `print` output in the console. `textual serve app.py` (textual-serve) serves it in a browser.
- `App(watch_css=True)` reloads `CSS_PATH` files on save without devtools.
- `TEXTUAL_ANIMATIONS=none` disables animations (also settable as `app.animation_level`).
- Agent driving a live app: run it in a pymux pane and read the screen (pymux skill); for assertions use Pilot, not screen scraping.
