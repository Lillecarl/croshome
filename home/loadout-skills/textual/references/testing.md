# Testing

Upstream: `docs/guide/testing.md`; Textual's own suite in `tests/` (and `tests/snapshot_tests/`) shows every idiom. Demo: `demo/tests/`.

## Three layers

| layer | catches | speed | demo file |
| --- | --- | --- | --- |
| pure tests of the model | logic bugs | instant | `test_model.py` |
| Pilot tests (headless app, real events) | wiring: keys, clicks, messages, screens, workers, state | ~0.1 s each | `test_app.py`, `test_widgets.py` |
| SVG snapshots | what the user sees: layout, colors, overlap | ~0.5 s each | `test_snapshots.py` |

Most assertions belong in the first two; a few snapshots per screen guard the look. Pilot tests passed while a docked bar hid the Header -- only a snapshot or a geometry check sees that.

## Setup

- Packages: `pytest`, `pytest-textual-snapshot` (brings `syrupy`), plus `anyio` (its pytest plugin) or `pytest-asyncio`. All in nixpkgs.
- anyio (house rule) -- Textual needs asyncio, so pin the backend in `conftest.py`:
  ```python
  @pytest.fixture
  def anyio_backend() -> str:
      return "asyncio"
  ```
  and `pytestmark = pytest.mark.anyio` in each async test module.
- pytest-asyncio alternative: `asyncio_mode = "auto"` in `[tool.pytest.ini_options]` (what Textual itself uses).
- Inject fakes through the App constructor (`TaskBoard(MemorySource(...))`); never patch modules.

## Pilot

```python
async def test_add(source: MemorySource) -> None:
    app = TaskBoard(source)
    async with app.run_test(size=(80, 24)) as pilot:   # headless; default size 80x24
        await settle(pilot)
        await pilot.press("a")                          # key names as `textual keys` shows
        assert isinstance(app.screen, AddTask)
        await pilot.press(*"milk", "enter")             # one key per character
        await settle(pilot)
        assert source.tasks[-1].title == "milk"
```

- `press(*keys)`: `"enter"`, `"escape"`, `"space"`, `"slash"`, `"ctrl+r"`, `"down"`; characters type themselves.
- `click(selector_or_type, offset=(x, y), times=2, shift=, control=, meta=)`: clicks whatever is on top at that point, as a user would. `hover`, `mouse_down`/`mouse_up`, `double_click`, `triple_click`.
- `resize_terminal(w, h)`; `run_test(size=...)` for the start size.
- `pause()` waits until pending messages are processed; `pause(delay)` sleeps first. Never `anyio.sleep` to wait.
- `wait_for_animation()` / `wait_for_scheduled_animations()` before asserting animated values.
- Workers are not messages: `pause()` does not wait for them. Settle helper used everywhere in the demo:
  ```python
  async def settle(pilot: Pilot[None]) -> None:
      await pilot.app.workers.wait_for_complete()
      await pilot.pause()
  ```
- Read state through the app: `app.query_one("#tasks", DataTable).row_count`, `app.screen`, `app.focused`, reactives, the fake's recorded calls. `widget.render()` returns the rendered value of a `render()` widget.
- `run_test(message_hook=seen.append)` records every message processed -- once per node a bubbling message reaches (measured: 3 entries per `FilterBar.Changed` under FilterBar -> Screen -> App). Dedupe by identity: `{id(m): m for m in seen if isinstance(m, FilterBar.Changed)}.values()`.
- Notifications: `app._notifications` (no public reader; Textual's tests use it). Recorded even without `run_test(notifications=True)`, which only draws the toasts (needed for snapshots of them).
- Bindings state: `app.check_action("name", ())` returns what the footer uses.
- `run_test(tooltips=True)` to test tooltips.
- An unhandled exception in the app (handler or worker) fails the test with the traceback when the context exits.

## Geometry checks

Cheap guard against layout bugs without a snapshot:

```python
header, footer = app.query_one(Header).region, app.query_one(Footer).region
for widget in (app.query_one(FilterBar), app.query_one(Progress)):
    assert widget.region.area > 0
    assert not widget.region.overlaps(header)
    assert not widget.region.overlaps(footer)
```

`region` is screen coordinates; `size`, `content_region`, `scrollable_content_region` also exist. Prove the check fails on the broken layout once: with `dock: top` on the filter bar it reported `FilterBar().region` `Region(x=1, y=0, ...)` overlapping the header.

## Snapshots

```python
SnapCompare = Callable[..., bool]   # the fixture has no type hints

def test_board(snap_compare: SnapCompare, source: MemorySource) -> None:
    assert snap_compare(TaskBoard(source), terminal_size=(60, 14))

def test_after_input(snap_compare: SnapCompare, source: MemorySource) -> None:
    async def run_before(pilot: Pilot[None]) -> None:
        await pilot.app.workers.wait_for_complete()
        await pilot.press("space", "slash", *"the")
    assert snap_compare(TaskBoard(source), run_before=run_before, terminal_size=(60, 14))
```

- Sync test functions: `snap_compare` runs the app on its own loop. Takes an `App` instance (fakes injected) or a path to a file holding one (relative to the test file; that file must not call `run()`).
- `press=[...]` (`"_"` pauses), `terminal_size=(w, h)`, `run_before=async fn(pilot)`. It waits for animations, but not for workers: wait in `run_before`.
- Stored as `tests/__snapshots__/<module>/<test>.raw` (SVG). First run fails ("no history"); create with `pytest --snapshot-update`.
- **Look before accepting.** Render and read each SVG: `rsvg-convert --zoom 1.5 -o $SCRATCH/x.png tests/__snapshots__/.../x.raw` (nixpkgs `librsvg`), then open the PNG with the image reader. `--snapshot-update` declares the current output correct; an unread update hides bugs.
- On failure the plugin writes an HTML diff report, default `./snapshot_report.html`. Pass `--snapshot-report=$SCRATCH/report.html` with `=`. The space form `--snapshot-report PATH` broke conftest imports (`No module named 'taskboard'`), measured. Or gitignore it: jj snapshots untracked files into the commit.
- Deterministic: SVGs made on the host matched inside the Nix build sandbox (Textual 8.2.8, pytest-textual-snapshot 1.1.0). Keep them that way: fixed data, no clocks or random ids in the view (inject the time), no spinner on screen at capture (`LoadingIndicator` animates).
- Changing a color made all three demo snapshots fail with `AssertionError: assert False` plus the report path: expected.

## In the build

Run everything in the package's check phase (demo `package.nix`): `ruff check`, `ruff format --check`, `mypy --strict`, then `pytestCheckHook` with `pytest-textual-snapshot` in `nativeCheckInputs`. `nix build --file demo` -> 20 passed, 3 snapshots passed.

## Slow fakes and real terminals

- An instant fake hides loading states. Give the fake a gate the test opens (`MemorySource(gate=anyio.Event())`): assert the loading state, `gate.set()`, settle, then assert focus and bindings (`test_table_keeps_focus_through_a_slow_load`).
- Pilot runs headless, so terminal focus, timing and real IO differ. Walk the main flow once in a real pty before calling the app done: start it in a pymux pane, send keys, wait for text, capture the screen (SKILL.md). Two focus bugs passed every Pilot test and showed up only there.

Iterate in the package's environment: `PYTHONDONTWRITEBYTECODE=1 pynix develop --file . -- python -m pytest -q -p no:cacheprovider --snapshot-report=$SCRATCH/report.html`. The flags keep `__pycache__`, `.pytest_cache` and the report out of the tree; a Nix path literal (a skill directory) copies them into the store otherwise.

## Testing a widget alone

Host it in a minimal app inside the test (`demo/tests/test_widgets.py`):

```python
class Host(App[None]):
    def compose(self) -> ComposeResult:
        yield FilterBar()

async def test_filter_bar_reports_typing_and_clear() -> None:
    seen: list[Message] = []
    async with Host().run_test(message_hook=seen.append) as pilot:
        await pilot.press("x")          # the screen auto-focuses the first focusable widget
        await pilot.click("#clear")
        await pilot.pause()
        changes = {id(m): m for m in seen if isinstance(m, FilterBar.Changed)}
        assert [m.query for m in changes.values()] == ["x", ""]
```
