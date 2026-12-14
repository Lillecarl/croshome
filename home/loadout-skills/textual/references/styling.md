# Styling (TCSS)

Upstream: `docs/guide/{CSS,styles,layout,design}.md`, `docs/styles/<property>.md` (one page per property), `docs/how-to/{design-a-layout,center-things,work-with-containers}.md`.

## Where CSS goes

| place | for |
| --- | --- |
| widget `DEFAULT_CSS` | the widget's own look; scoped, lowest specificity |
| `CSS_PATH = "app.tcss"` (App or Screen) | layout and placement; relative to the module file; list for several |
| `CSS = """..."""` (App or Screen class var) | small apps; same priority as CSS_PATH |
| `widget.styles.x = ...` in Python | values computed at runtime only (animations, user-chosen sizes) |

Prefer classes toggled from Python (`set_class`) over setting `styles` directly: the stylesheet stays the single source of looks.

## Selectors

- `Button` type selectors also match subclasses (unlike browser CSS). `#id`, `.class`, `*`.
- Combinators: descendant `A B`, child `A > B`. Specificity: ids > classes/pseudo-classes > types; ties go to the later rule. `!important` exists; avoid.
- Pseudo-classes: `:focus`, `:focus-within`, `:blur`, `:hover` (in source, not in the docs list), `:disabled`, `:enabled`, `:empty`, `:first-child`, `:last-child`, `:first-of-type`, `:last-of-type`, `:even`, `:odd`, `:dark`, `:light`, `:inline`.
- Nesting (preferred, keeps one widget's rules together):
  ```css
  #tasks {
      border: round $primary 50%;
      &:focus { border: round $primary; }
      .cell { padding: 0 1; }       /* descendant */
  }
  ```
- Variables: `$name: value;` defined at top level; usable only in values, not selectors.

## Box model and sizing

- Default `box-sizing: border-box`: `width`/`height` include padding and border.
- Units: cells (bare int), `%` (of parent), `fr` (share of remaining space), `w`/`h` (of parent width/height), `vw`/`vh` (of screen), `auto` (fit content).
- `height: auto` on containers whose children set the size; a widget defaults to filling width (`1fr`-like) and to its content height for most built-ins.
- Terminal cells are about twice as tall as wide: `padding: 1 2`, `grid-gutter: 1 2` look even.
- Adjacent vertical margins collapse to the larger one.
- `min-width`, `max-width`, `min-height`, `max-height`.
- `border: <type> <color> [alpha%]` types: `ascii blank block dashed double heavy hidden hkey inner none outer panel round solid tab tall thick vkey wide`; `border-title-align`. `outline` draws over content without taking space.
- `overflow-x/y: auto|scroll|hidden`; scroll containers (`VerticalScroll`) for long content.

## Layout

- `layout: vertical` (Screen default) | `horizontal` | `grid`. Containers `Vertical`, `Horizontal`, `Grid` set it.
- Center: `align: center middle` on the parent aligns children; `content-align: center middle` aligns a widget's own text; `text-align` for lines.
- Grid: `grid-size: <cols> [<rows>]`, `grid-columns: 1fr 2fr`, `grid-rows: auto 1fr`, `grid-gutter: 1 2`; on cells `column-span`, `row-span`. Not browser CSS Grid.
- `dock: top|bottom|left|right` pins a widget to an edge of its parent, out of flow. **Each docked widget starts at the edge; two on one edge overlap.** `Header`/`Footer` already dock, so put toolbars and status lines in the normal flow and give the main area `height: 1fr`.
- Layers: parent `layers: base overlay;`, child `layer: overlay;` -- later layers draw on top (popups, floating buttons).
- `offset: x y` shifts a widget after layout (no effect on others).
- `display: none` removes from layout; `visibility: hidden` keeps the space. Toggle from Python: `widget.display = False`.

## Themes and color

- Built-in themes switchable via the command palette (`ctrl+p` -> theme). `textual colors` (textual-dev) previews every variable.
- Register your own in `on_mount`:
  ```python
  self.register_theme(Theme(name="mine", primary="#88C0D0", ..., dark=True, variables={"footer-key-foreground": "#88C0D0"}))
  self.theme = "mine"
  ```
- Base variables: `$primary $secondary $accent $foreground $background $surface $panel $boost $warning $error $success`. Shades: `$primary-lighten-1..3`, `$primary-darken-1..3`. Muted backgrounds: `$primary-muted` etc.
- Text: `$text` (auto contrast against whatever background), `$text-muted`, `$text-disabled`, `$text-primary`/`-secondary`/`-accent`/`-warning`/`-error`/`-success` (legible on `$background`, `$surface`, `$panel` and the matching `-muted`). Use these, not raw colors, for text.
- Component variables (override in `Theme(variables=...)`): `$border`, `$border-blurred`, `$block-cursor-*`, `$input-cursor-*`, `$input-selection-background`, `$scrollbar*`, `$link-*`, `$footer-*`, `$button-*`.
- App-specific variables: override `get_theme_variable_defaults()` returning `{"my-var": "#hex"}`; themes may override them in `variables`.
- Alpha: `background: $primary 50%;` or `#rrggbbaa`. `color: auto 80%` picks a legible text color.
- `App(ansi_color=True)` uses the terminal's own palette (themes then mostly off); default truecolor.

## Inline apps

`run(inline=True)`: the app renders below the prompt. Style with `:inline` (`Screen:inline { height: 20; border: none; }`); height defaults to content.

## Debug a layout

- Temporarily `border: solid red;` or `background: red 20%;` on suspects.
- `textual run --dev` + edit `.tcss`: live reload.
- Pilot geometry: `widget.region`, `widget.size`, `widget.content_region` (testing reference), or snapshot + render the SVG.
