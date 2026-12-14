# Widgets

Upstream: `docs/guide/widgets.md`, `docs/widgets/*.md` (one page per built-in), `docs/how-to/render-and-compose.md`.

## Use a built-in first

`python -c 'import textual.widgets as w; print(w.__all__)'` lists them. Common: `Button`, `Input` (validators, `compact=True`), `TextArea`, `DataTable`, `ListView`, `OptionList`, `SelectionList`, `Select`, `Tree`/`DirectoryTree`, `Tabs`/`TabbedContent`, `Collapsible`, `Checkbox`, `Switch`, `RadioSet`, `ProgressBar`, `Sparkline`, `Digits`, `Markdown`, `MarkdownViewer`, `Log`/`RichLog`, `Static`/`Label`, `Header`, `Footer`, `LoadingIndicator`, `ContentSwitcher`. Containers in `textual.containers`: `Vertical`, `Horizontal`, `Grid`, `VerticalScroll`, `HorizontalScroll`, `Center`, `Middle`, `Container`.

## Choose the base

| need | base | example in demo |
| --- | --- | --- |
| text derived from state | `Widget` + `render() -> str \| Content \| renderable` + reactives | `Progress` |
| fixed or rarely changing content | `Static`/`Label` + `.update(...)` | dialog error label |
| a group of widgets acting as one | container (`Horizontal`, `Vertical`, `Widget`) + `compose()` | `FilterBar` |
| huge scrolling data | `ScrollView` + Line API | (DataTable is built this way) |

`render()` is re-run on `refresh()` and after any `reactive` (not `var`) change. Keep it pure: read state, return content.

## Compound widget recipe

```python
class FilterBar(Horizontal):
    DEFAULT_CSS = """
    FilterBar { height: auto; Input { width: 1fr; } }
    """

    class Changed(Message):                 # public API: what the widget tells its parent
        def __init__(self, query: str) -> None:
            super().__init__()
            self.query = query

    def compose(self) -> ComposeResult:
        yield Input(id="filter", compact=True)
        yield Button("Clear", id="clear", compact=True)

    @on(Input.Changed, "#filter")
    def _relay(self, event: Input.Changed) -> None:
        event.stop()                        # parent sees FilterBar.Changed, not Input.Changed
        self.post_message(self.Changed(event.value))

    @on(Button.Pressed, "#clear")
    def clear(self) -> None:                # also callable by the parent: attributes/methods down
        self.query_one("#filter", Input).value = ""
```

- Public surface = constructor args, reactives, methods, nested `Message` classes. Children and their ids are private; the parent never queries inside.
- Constructor: accept and forward `name`, `id`, `classes`, `disabled` (`super().__init__(name=name, id=id, classes=classes)`) so it can be placed and styled like a built-in.
- Expose state as reactives the parent can set (attributes down) and `data_bind` to.
- `can_focus = True` on a custom widget that handles keys; `BINDINGS` on the widget apply while it (or a descendant) has focus.
- `border_title` / `border_subtitle` show on a border; `tooltip` for hints.
- `self.loading = True` covers the widget with a spinner.

## DEFAULT_CSS

- The widget's own look lives in `DEFAULT_CSS`; placement (dock, margin, size in a layout) lives in the app's `.tcss`.
- Scoped: rules apply to the widget and its descendants only (`SCOPED_CSS = False` to opt out). Lower specificity than app CSS, so apps override without `!important`.
- Use theme variables (`$primary`, `$text-muted`, ...) never literal colors, so themes work.
- State styling via classes: `set_class(cond, "-complete")`, `add_class`, `toggle_class`, or `reactive(..., toggle_class="-active")`. Leading `-` marks internal classes by convention.
- `DEFAULT_CLASSES = "a b"` gives every instance classes.

## Component classes

For parts of one widget that are rendered (not child widgets) but should be stylable:

```python
COMPONENT_CLASSES: ClassVar[set[str]] = {"board--done"}
DEFAULT_CSS = "Board > .board--done { color: $text-success; }"
style = self.get_component_rich_style("board--done")   # or get_visual_style
```

Name them `<widget>--<part>` to avoid clashes.

## Content and markup

- Markup in strings: `"[b]bold[/b] [$accent]accent[/] [@click=app.bell]link[/]"`; theme variables work as colors. Escape user text: `from textual.markup import escape`, or pass `Content(text)` (never markup-parsed). `Static(markup=False)` turns parsing off.
- `Content.from_markup("Hello [b]$name", name=user)` substitutes variables safely.
- Rich renderables (Table, Syntax, Panel) can be returned from `render()` or given to `Static`.

## Line API (large data)

Subclass `ScrollView`, set `virtual_size`, implement `render_line(y) -> Strip`; Textual asks only for visible lines. Use for thousands of rows when DataTable does not fit. `refresh_line(y)` / `refresh(region)` repaint parts. Upstream examples: `docs/examples/guide/widgets/checker*.py`.

## Reuse checklist

- Works with no app-specific globals: dependencies via constructor or reactives.
- Talks only through messages; no `self.app.something` reaching sideways (the app reference is fine for `notify` and themes).
- Looks right under every theme (`textual colors`, or snapshot it under two themes).
- Has its own Pilot test in a minimal host app (testing reference).
