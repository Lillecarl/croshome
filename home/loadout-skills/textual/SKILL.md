---
name: textual
description: Build, style and test terminal UIs with Textual (Python) -- app structure, custom and compound widgets, reactivity, screens, workers, TCSS styling and themes, Pilot tests and SVG snapshot tests. Load before writing or changing a Textual app or widget, its .tcss, or its tests. Ships a tested demo app in demo/.
---

# Textual

Checked against Textual 8.2.8 (nixpkgs `python3Packages.textual`). Upstream docs and source for exactly that version:
`pynix build --file /etc/nixpkgs --attr python3Packages.textual.src --print-out-paths` -> `docs/guide/*.md`, `docs/widgets/*.md`, `docs/styles/*.md`, `src/textual/`, `tests/`. Read there instead of guessing an API.

`demo/` is a working app with every rule below applied: `src/taskboard/` (model, source, widgets, screens, app, app.tcss), `tests/` (pure, Pilot, snapshot), `package.nix` (ruff, mypy strict, pytest in the build). Copy its shape for a new app. Verdict: `pynix build --file "$(readlink -f <this skill dir>)/demo"` (the installed skill dir is a symlink, which `--file` refuses).

## Shape of a reliable app

- **Logic outside Textual.** Rules are pure functions over immutable data (`demo/src/taskboard/model.py`): tested without an app, reused anywhere.
- **IO behind a Protocol, injected through `App.__init__`.** Tests pass a fake (`MemorySource`); `__main__` passes the real one. Never construct clients inside widgets.
- **App = wiring.** Compose widgets, hold state in reactives, translate actions and messages into model calls.
- **Attributes down, messages up.** A parent sets a child's attributes/calls its methods; a child only `post_message`s to ancestors. Siblings talk through the parent. This is what makes a widget reusable.
- **State as immutable values in reactives** (`tuple`, frozen dataclass). Assigning a new value is the change Textual sees; mutating a list needs `mutate_reactive` and is easy to forget.
- **IO in workers**, never awaited in a handler: a handler that awaits blocks that widget's message queue. `@work(exclusive=True, group=...)` cancels the stale request.
- **Type it.** `App[ReturnType]`, `ModalScreen[ResultType]`, `query_one("#id", Type)`, `reactive[T]`, `ClassVar[list[BindingType]]` for `BINDINGS`. mypy strict passes on Textual.
- House Python rules (python skill) apply: anyio for your own async code; Textual itself runs on asyncio, and anyio runs on top of it.

## Traps (each measured)

- **Name clashes with base classes fail at runtime, far away.** A reactive named `query` replaced `DOMNode.query()`; the built-in `focus` action then raised `TypeError: 'str' object is not callable`. `action_toggle` overrides DOMNode's built-in `toggle` action. Avoid for reactives/methods/actions: `query`, `name`, `id`, `classes`, `styles`, `size`, `region`, `app`, `screen`, `parent`, `children`, `title`, `log`, `refresh`, `render`, `focus`, `notify`, `loading`, `disabled`, `visible`, `display`. mypy strict flags most of them (`assignment`/`override` errors) -- run it.
  Built-in action names: `add_class back bell blur change_theme command_palette copy_text dismiss focus focus_next focus_previous help_quit hide_help_panel maximize minimize notify page_* pop_screen push_screen quit remove_class screenshot scroll_* show_help_panel simulate_key suspend_process switch_mode switch_screen toggle toggle_class toggle_dark`.
- **Two widgets docked to the same edge overlap.** `Header`/`Footer` already dock top/bottom; a second `dock: top` widget hid the Header, a `dock: bottom` status bar sat under the Footer. Pilot state tests still passed. Keep other widgets in normal flow (`height: 1fr` on the main area pushes the rest down) and test geometry (see testing reference).
- **Watchers run before widgets exist.** A reactive with a watcher that queries the DOM: `var(default, init=False)`, or `set_reactive(Cls.attr, value)` in `__init__`. Otherwise `NoMatches` on startup.
- **A loading widget cannot hold focus** (`Widget.focusable` is False while `loading`). `table.focus()` in `on_mount`, then a worker setting `table.loading = True`: in a real terminal the deferred focus was dropped and auto-focus picked the filter input, so `a` typed a letter instead of opening the dialog. Headless runs won the race and passed. Fix: `AUTO_FOCUS = "#tasks"` and refocus when loading ends (`if self.focused is None: table.focus()`).
- **`App.AUTO_FOCUS` is every screen's default.** The default `"*"` focuses the first focusable widget in DOM order. A screen with `AUTO_FOCUS = None` (the default) uses the App's. Setting `App.AUTO_FOCUS = "#tasks"` left the modal with nothing focused, and typed text went nowhere. Give each screen its own `AUTO_FOCUS`.
- **Relative `CSS_PATH` resolves against the module of the concrete class.** A subclass of the App in another file looked for `app.tcss` beside itself and crashed (`StylesheetError: unable to read CSS file`).
- **`check_action` runs before compose finishes** (footer render). Use `query_one_optional`. Return `True` enabled, `None` shown greyed out, `False` hidden; call `refresh_bindings()` when the inputs change.
- **Thread workers** (`thread=True`, required for a sync function) must not touch widgets or reactives: `app.call_from_thread(...)` or `post_message` (thread-safe). Cancellation there is cooperative: check `get_current_worker().is_cancelled`.
- **A worker exception exits the app** unless `exit_on_error=False`; catch expected errors in the worker and `notify`.
- **`recompose=True` reactives** rebuild children: stateful children (`Input`, `DataTable`, `TextArea`) lose their state, and stored references go stale.
- **`DataTable.clear()` resets the cursor**; save `cursor_row` and `move_cursor` back after a re-render.
- **Focused `Input` eats printable keys**: app bindings on letters do not fire while typing; the footer hides them. Bind `escape`/`ctrl+...`, or a priority binding (`Binding(..., priority=True)`) only for global keys.
- **`run_test(message_hook=...)` records a bubbling message once per node it reaches** (3x for widget -> Screen -> App). Dedupe by `id(m)` before counting.
- **Snapshot report lands in cwd** (`snapshot_report.html`). In a jj repo it gets committed: pass `--snapshot-report=$SCRATCH/report.html` (with `=`: the space form made pytest fail to import the package from conftest) or gitignore it.
- **Headless is not a terminal.** Timing, terminal focus and real file IO differ. Before calling an app done, run it once in a real pty (pymux pane: `pane.sendline` to start, `pane.send` keys, `pane.wait_until` text, `pane.capture`) and walk the main flow. That run found both focus bugs above. Then turn each finding into a Pilot test.

## References

Read the one the task touches:

| file | covers |
| --- | --- |
| [references/app.md](references/app.md) | App, compose/mount, events and `@on`, bindings and actions, reactivity, screens and modes, workers, command palette, running and devtools |
| [references/widgets.md](references/widgets.md) | custom widgets: `render`, compound widgets, custom messages, `DEFAULT_CSS`, component classes, Line API, choosing built-ins |
| [references/styling.md](references/styling.md) | TCSS: selectors, specificity, nesting, box model, units, layouts (vertical, horizontal, grid, dock, layers), themes and variables |
| [references/testing.md](references/testing.md) | pytest setup, Pilot, settling, message hooks, geometry checks, SVG snapshots, Nix builds |
