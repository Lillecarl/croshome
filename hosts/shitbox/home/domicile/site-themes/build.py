"""Build a Chromium extension from Catppuccin's userstyles, its colours live.

    build.py <userstyles> <remote css> <here> <out>

<remote css> holds each stylesheet the styles import, named by the sha256 of
its URL. <here> holds live.js and the extension's own scripts.

Each style compiles its light half as latte and its dark half as mocha, so
its per-flavour rules keep their meaning; the desk's light or dark picks the
half. live.js makes every palette colour a CSS variable, which the extension
sets from the desk's theme.
"""

from __future__ import annotations

import colorsys
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Iterator

HEADER = re.compile(r"/\* ==UserStyle==.*?==/UserStyle== \*/", re.DOTALL)
VAR = re.compile(r'^@var\s+(\w+)\s+([\w-]+)\s+"[^"]*"\s+(.*)$', re.MULTILINE)
LIBRARY = re.compile(r'@import\s+"https://userstyles\.catppuccin\.com/lib/([^"]+)"\s*;')
REMOTE = re.compile(r'@import\s+(?:\(css\)\s*)?url\("([^"]+)"\)([^;]*);')
KEPT = re.compile(r"/\*!remote(-accent)? (\S+) (.*?)\*/")
RULE = re.compile(r'(domain|url-prefix|url|regexp)\(\s*"((?:[^"\\]|\\.)*)"\s*\)')
DOCUMENT = "@-moz-document"
COMPLETE_HOST = re.compile(
    r"\^?https?\??:\\?/\\?/(?:\(www\\?\.\)\?)?([a-z0-9-]+(?:\\?\.[a-z0-9-]+)+)(?=[/(:$\\]|$)"
)
ADDRESS = re.compile(r"[\d.]+")


@dataclass(frozen=True, slots=True)
class Rule:
    kind: str
    value: str


@dataclass(frozen=True, slots=True)
class Section:
    rules: tuple[Rule, ...]
    css: str


def default_of(kind: str, spec: str) -> str:
    """Return a @var's own default, as Less source."""
    match kind:
        case "select":
            options: list[str] = json.loads(spec)
            chosen = next((each for each in options if each.endswith("*")), options[0])
            return chosen.split(":")[0].rstrip("*")
        case "range" | "number":
            parts = [each.strip() for each in spec.strip("[]").split(",")]
            unit = next((each.strip("'\"") for each in parts if each[:1] in "'\""), "")
            return parts[0] + unit
        case _:
            return spec.strip()


FLAVORS: Final = {"lightFlavor": "latte", "darkFlavor": "mocha"}
# `accent` is a palette entry live() adds. A remote sheet's URL names a real
# one, and its colours become variables by their hex anyway.
CHOSEN: Final = {**FLAVORS, "accentColor": "accent"}
REMOTE_ACCENT: Final = "mauve"

type Palette = dict[str, str]


def variables(header: str) -> dict[str, str]:
    return {
        name: CHOSEN.get(name) or default_of(kind, spec)
        for kind, name, spec in VAR.findall(header)
    }


def local(source: str, library: Path) -> str:
    return LIBRARY.sub(lambda found: f'@import "{library / found[1]}";', source)


ENTRY = re.compile(r"@(\w+): (#[0-9a-f]{6});")
FILTER = re.compile(r"@(\w+): brightness\(0\)[^;]*;")
TABLE_LINE = re.compile(r"^(\s*@(latte|mocha):\s*\{)(.*)(\};)$", re.MULTILINE)


def flavors(std: str) -> dict[str, Palette]:
    """Latte's and mocha's palettes in lib/std/v1.less, with mauve as `accent`."""
    found: dict[str, Palette] = {}
    for line in TABLE_LINE.finditer(std):
        entries = dict(ENTRY.findall(line[3]))
        if entries:
            found[line[2]] = {**entries, "accent": entries[REMOTE_ACCENT]}
    return found


def counted(pattern: str, repl: str, text: str, flags: int = 0) -> str:
    done, count = re.subn(pattern, repl, text, flags=flags)
    if count != 1:
        raise ValueError(f"{pattern!r} matched {count} times in lib/std/v1.less")
    return done


def live(std: str) -> str:
    """lib/std/v1.less with latte's and mocha's colours live (see live.js)."""

    def line(found: re.Match[str]) -> str:
        entries = found[3]
        if ENTRY.search(entries):
            accent = dict(ENTRY.findall(entries))[REMOTE_ACCENT]
            entries = (
                ENTRY.sub(r"@\1: ctp(\1, \2);", entries)
                + f"@accent: ctp(accent, {accent}); "
            )
        else:
            entries = FILTER.sub(r'@\1: ~"var(--ctp-live-\1-filter)";', entries)
            entries += '@accent: ~"var(--ctp-live-accent-filter)"; '
        return found[1] + entries + found[4]

    std = TABLE_LINE.sub(line, std)
    std = counted(r"@rgb: red\(@color\).*?;", "@rgb: ctp-rgb(@color);", std)
    return counted(r"@raw: e\(.*?\);", "@raw: ctp-hsl(@color);", std, re.DOTALL)


def copied(library: Path, to: Path) -> Path:
    """Copy the library, whose files import each other from the web."""
    for path in library.rglob("*.less"):
        copy = to / path.relative_to(library)
        copy.parent.mkdir(parents=True, exist_ok=True)
        text = local(path.read_text(), to)
        copy.write_text(live(text) if copy == to / "std" / "v1.less" else text)
    return to


# A recipe is live.js's JSON, which palette.js reads.
type Recipe = list[object]


@dataclass(frozen=True, slots=True)
class Compiled:
    css: str
    # What printed a static colour from a live one, by function.
    statics: Counter[str]
    # The derived colours whose channels the style reads, by id.
    derived: dict[str, Recipe]


def compiled(
    source: str,
    values: dict[str, str],
    library: Path,
    plugin: Path,
    palettes: dict[str, Palette],
) -> Compiled:
    """Compile Less to CSS, remote imports kept in place for `inlined`."""
    urls = {**values, "accentColor": REMOTE_ACCENT}

    def kept(found: re.Match[str]) -> str:
        url = re.sub(r"@\{([\w-]+)\}", lambda name: urls[name[1]], found[1])
        # A sheet fetched by accent wears it as its primary colour.
        marker = "remote-accent" if "@{accentColor}" in found[1] else "remote"
        return f"/*!{marker} {url} {found[2].strip()}*/"

    source = REMOTE.sub(kept, local(source, library))
    prelude = "".join(f"@{name}: {value};\n" for name, value in values.items())
    done = subprocess.run(
        ["lessc", f"--plugin={plugin}", "-"],
        input=prelude + source,
        capture_output=True,
        text=True,
        check=False,
        # live.js maps literal colours to these palettes' nearest.
        env={**os.environ, "CTP_PALETTES": json.dumps(palettes)},
    )
    if done.returncode != 0:
        raise RuntimeError(done.stderr)
    statics: Counter[str] = Counter()
    derived: dict[str, Recipe] = {}
    for line in done.stderr.splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "static":
            statics[rest] += 1
        elif kind == "derived":
            identifier, _, recipe = rest.partition(" ")
            derived[identifier] = json.loads(recipe)
        else:
            print(line, file=sys.stderr)
    return Compiled(done.stdout, statics, derived)


HEX = re.compile(r"#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?\b")
RGB = re.compile(
    r"rgba?\(\s*(\d{1,3}),\s*(\d{1,3}),\s*(\d{1,3})\s*(?:,\s*([\d.]+%?)\s*)?\)"
)


def live_hex(css: str, palettes: dict[str, Palette], *, accent: bool = False) -> str:
    """
    Turn the palettes' colours in `css`, as hex or rgb(), into the variables
    live.js prints. With `accent`, REMOTE_ACCENT's colour is the accent.
    """
    names: dict[str, str] = {}
    for palette in palettes.values():
        for name, color in palette.items():
            if name != "accent" and names.setdefault(color[1:], name) != name:
                raise ValueError(f"{color} is both {names[color[1:]]} and {name}")
    if accent:
        names = {
            color: "accent" if name == REMOTE_ACCENT else name
            for color, name in names.items()
        }

    def live(name: str, alpha: str | None) -> str:
        if alpha is None:
            return f"var(--ctp-live-{name})"
        return f"rgb(from var(--ctp-live-{name}) r g b / {alpha})"

    def from_hex(found: re.Match[str]) -> str:
        name = names.get(found[1].lower())
        if name is None:
            return found[0]
        alpha = None if found[2] is None else f"{int(found[2], 16) / 255:.3g}"
        return live(name, alpha)

    def from_rgb(found: re.Match[str]) -> str:
        channels = [int(found[each]) for each in (1, 2, 3)]
        name = names.get("".join(f"{each:02x}" for each in channels))
        return found[0] if name is None else live(name, found[4])

    return RGB.sub(from_rgb, HEX.sub(from_hex, css))


ANY_RGB = re.compile(
    r"rgba?\(\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)\s*(?:,\s*([\d.]+%?)\s*)?\)"
)
# How far, per channel out of 255, a shade may sit from the mix that explains it.
MIX_TOLERANCE: Final = 1.0
# Degrees of hue and points of saturation an hsl() literal may differ by.
HUE_TOLERANCE: Final = 0.5
HSL = re.compile(r"hsl\(\s*([\d.]+),\s*([\d.]+)%,\s*(-?[\d.]+)%\s*\)")
type Rgb = tuple[float, float, float]


def rgb_of(color: str) -> Rgb:
    return (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16))


def as_mix(shade: Rgb, palette: Palette, accent: bool) -> str | None:
    """
    `shade` as color-mix() of two of `palette`'s colours, or one and black or
    white, which a remote sheet's build derived it as; None for no such mix.
    """
    named = {
        ("accent" if accent and name == REMOTE_ACCENT else name): rgb_of(color)
        for name, color in palette.items()
        if name != "accent"
    }
    toward = {**named, "white": (255.0, 255.0, 255.0), "black": (0.0, 0.0, 0.0)}
    best: tuple[float, str, str, float] | None = None
    for start, a in named.items():
        for end, b in toward.items():
            step = [b[i] - a[i] for i in range(3)]
            length = sum(each * each for each in step)
            if start == end or length == 0:
                continue
            weight = sum((shade[i] - a[i]) * step[i] for i in range(3)) / length
            if not 0 <= weight <= 1:
                continue
            error = max(abs(a[i] + weight * step[i] - shade[i]) for i in range(3))
            if error <= MIX_TOLERANCE and (best is None or error < best[0]):
                best = (error, start, end, weight)
    if best is None:
        return None
    _, start, end, weight = best

    def css(name: str) -> str:
        return name if name in {"white", "black"} else f"var(--ctp-live-{name})"

    return f"color-mix(in srgb, {css(start)} {100 * (1 - weight):.4g}%, {css(end)})"


def as_hsl_step(shade: Rgb, palette: Palette, accent: bool) -> str | None:
    """
    `shade` as one of `palette`'s colours with its saturation and lightness
    moved, which Sass's darken(), lighten() and scale-color() make; None for
    no colour with its hue.
    """
    _, shade_light, shade_sat = colorsys.rgb_to_hls(*(each / 255 for each in shade))
    best: tuple[float, str, float, float] | None = None
    for name, color in palette.items():
        if name == "accent":
            continue
        hue, light, sat = colorsys.rgb_to_hls(*(each / 255 for each in rgb_of(color)))
        moved = colorsys.hls_to_rgb(hue, shade_light, shade_sat)
        error = max(abs(moved[i] * 255 - shade[i]) for i in range(3))
        if error > MIX_TOLERANCE:
            continue
        cost = abs(shade_light - light) + abs(shade_sat - sat)
        if best is None or cost < best[0]:
            live = "accent" if accent and name == REMOTE_ACCENT else name
            best = (cost, live, (shade_sat - sat) * 100, (shade_light - light) * 100)
    if best is None:
        return None
    _, name, saturation, lightness = best
    return (
        f"hsl(from var(--ctp-live-{name}) h clamp(0, s + {saturation:.4g}, 100)"
        f" clamp(0, l + {lightness:.4g}, 100))"
    )


def oklab(rgb: Rgb) -> Rgb:
    def linear(channel: float) -> float:
        channel /= 255
        return (
            channel / 12.92
            if channel <= 0.04045
            else ((channel + 0.055) / 1.055) ** 2.4
        )

    r, g, b = (linear(each) for each in rgb)
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * l_ + 0.793617785 * m_ - 0.0040720468 * s_,
        1.9779984951 * l_ - 2.428592205 * m_ + 0.4505937099 * s_,
        0.0259040371 * l_ + 0.7827717662 * m_ - 0.808675766 * s_,
    )


def nearest(shade: Rgb, palette: Palette, accent: bool) -> str:
    """`palette`'s colour nearest `shade` by OKLab distance, as live.js maps a literal."""
    at = oklab(shade)

    def distance(name: str) -> float:
        return sum(
            (x - y) ** 2 for x, y in zip(oklab(rgb_of(palette[name])), at, strict=True)
        )

    name = min((each for each in palette if each != "accent"), key=distance)
    return f"var(--ctp-live-{'accent' if accent and name == REMOTE_ACCENT else name})"


def live_shades(sheet: str, palette: Palette, accent: bool) -> str:
    """A Catppuccin sheet's derived shades, as mixes or steps of the live palette."""

    def as_live(shade: Rgb) -> str:
        return (
            as_mix(shade, palette, accent)
            or as_hsl_step(shade, palette, accent)
            or nearest(shade, palette, accent)
        )

    def with_alpha(mix: str, alpha: str | None) -> str:
        return mix if alpha is None else f"rgb(from {mix} r g b / {alpha})"

    def from_rgb(found: re.Match[str]) -> str:
        shade = (float(found[1]), float(found[2]), float(found[3]))
        mix = as_live(shade)
        return found[0] if mix is None else with_alpha(mix, found[4])

    def from_hex(found: re.Match[str]) -> str:
        mix = as_live(rgb_of(f"#{found[1]}"))
        if mix is None:
            return found[0]
        alpha = None if found[2] is None else f"{int(found[2], 16) / 255:.3g}"
        return with_alpha(mix, alpha)

    def from_hsl(found: re.Match[str]) -> str:
        # Sass lightens past 100% and darkens past 0%; CSS clamps. A palette
        # colour of the same hue and saturation is the one stepped.
        hue, sat, light = (float(found[each]) for each in (1, 2, 3))
        for name, color in palette.items():
            if name == "accent":
                continue
            ph, pl, ps = colorsys.rgb_to_hls(*(each / 255 for each in rgb_of(color)))
            if (
                abs(ph * 360 - hue) <= HUE_TOLERANCE
                and abs(ps * 100 - sat) <= HUE_TOLERANCE
            ):
                live = "accent" if accent and name == REMOTE_ACCENT else name
                return f"hsl(from var(--ctp-live-{live}) h s calc(l + {light - pl * 100:.4g}))"
        return found[0]

    sheet = HSL.sub(from_hsl, sheet)
    return HEX.sub(from_hex, ANY_RGB.sub(from_rgb, sheet))


def inlined(css: str, remote: Path, palettes: dict[str, Palette]) -> str:
    def content(found: re.Match[str]) -> str:
        sheet = (remote / hashlib.sha256(found[2].encode()).hexdigest()).read_text()
        accent = found[1] is not None
        sheet = live_hex(sheet, palettes, accent=accent)
        # A flavour's own sheet derives its other colours from its palette.
        flavor = next((each for each in palettes if each in found[2]), None)
        if flavor is not None:
            sheet = live_shades(sheet, palettes[flavor], accent)
        media = found[3].strip()
        return f"@media {media} {{\n{sheet}\n}}" if media else sheet

    return KEPT.sub(content, css)


def skip(css: str, at: int) -> int:
    """Return where the string or comment that starts at `at` ends, or `at`."""
    if css.startswith("/*", at):
        return css.index("*/", at) + 2
    if css[at] in "\"'":
        quote, end = css[at], at + 1
        while css[end] != quote:
            end += 2 if css[end] == "\\" else 1
        return end + 1
    return at


def braces(css: str, at: int) -> int:
    """Return where the block whose `{` is at `at` ends."""
    depth = 0
    while True:
        after = skip(css, at)
        if after != at:
            at = after
            continue
        if css[at] == "{":
            depth += 1
        elif css[at] == "}":
            depth -= 1
            if depth == 0:
                return at
        at += 1


def opening(css: str, at: int) -> int:
    while css[at] != "{":
        at = max(at + 1, skip(css, at))
    return at


def sections(css: str) -> Iterator[Section]:
    at = css.find(DOCUMENT)
    while at != -1:
        start = opening(css, at)
        end = braces(css, start)
        rules = tuple(
            # A CSS string's escapes.
            Rule(kind, re.sub(r"\\(.)", r"\1", value))
            for kind, value in RULE.findall(css[at:start])
        )
        if not rules:
            raise ValueError(f"no rules in {css[at:start]!r}")
        yield Section(rules, css[start + 1 : end].strip())
        at = css.find(DOCUMENT, end)


def hosts(rule: Rule) -> list[str] | None:
    """Return match patterns holding every page of `rule`, or None for none known."""
    match rule.kind:
        case "domain":
            host = rule.value
        case "url" | "url-prefix":
            # Another extension's pages, which no content script runs in.
            if not rule.value.startswith(("http://", "https://")):
                return []
            host = rule.value.split("://")[-1].split("/")[0].split(":")[0]
        case _:
            found = COMPLETE_HOST.match(rule.value)
            if found is None:
                return None
            host = found[1].replace("\\", "")
    if ADDRESS.fullmatch(host):
        return [f"*://{host}/*"]
    return [f"*://{host}/*", f"*://*.{host}/*"]


def words(rule: Rule) -> list[str]:
    return [
        each
        for each in re.findall(r"[a-z0-9-]{4,}", rule.value)
        if each not in {"http", "https"}
    ]


def scripts(name: str, style: list[Section]) -> Iterator[dict[str, object]]:
    """Yield the manifest's content_scripts entries, which are arbitrary JSON."""
    every = [rule for section in style for rule in section.rules]
    known = sorted({each for rule in every for each in hosts(rule) or ()})
    globs = sorted(
        {f"*{each}*" for rule in every if hosts(rule) is None for each in words(rule)}
    )
    common = {
        "js": ["palette.js", "apply.js", f"styles/{name}.js"],
        "run_at": "document_start",
        "all_frames": True,
    }
    if known:
        yield {"matches": known, **common}
    if globs:
        yield {"matches": ["*://*/*"], "include_globs": globs, **common}


@dataclass(frozen=True, slots=True)
class Built:
    sections: list[Section]
    statics: Counter[str]
    derived: dict[str, Recipe]


def build(
    style: Path,
    remote: Path,
    library: Path,
    plugin: Path,
    palettes: dict[str, Palette],
) -> Built:
    source = style.read_text()
    header = HEADER.search(source)
    if header is None:
        raise ValueError(f"{style} has no header")
    done = compiled(
        source[header.end() :], variables(header[0]), library, plugin, palettes
    )
    return Built(
        list(sections(inlined(live_hex(done.css, palettes), remote, palettes))),
        done.statics,
        done.derived,
    )


# A public key with no private key kept: the extension is never packed.
# Its id is febfalagllnkhkmacfgiinmcldnlgkne.
KEY: Final = (
    "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEApmqnAAmlTXYTJeaej6pQTlbCn+AovOri0uQop2qcq56qCUGD4Z8Bn8UqLqzjPWR6"
    "AyFpeKZLmz5wEMYiAP+pw46oD8pUp6dx5k0thMJFCs05v7zTJoH9Ku6i5tdv9HS6W2F1+yHRsj4x/pMimAY0z/Ql93yoRE6BibNWAx1HMON/"
    "XOP/Qmeqoa81p9zn6OwogawbEPufebH3fq8uvSUC2WnJONsD2Tgl8TJ37EZ6D/mdUP9DDwJnqBMUryq//1eyAlfajw8LSLcjtHCODhLOn00L"
    "0qKN2b+nDPtZl8umoQXCXMNnksqd9FDLBimmgdpDc1wF9vZtBDLZqC3p+fNbkQIDAQAB"
)

# Grey: these files show only until the background script has the desk's
# theme, and draws the icons in its accent from then on.
GREY: Final = (0x80, 0x80, 0x80)
ICON_SIZES: Final = (16, 32)
type IconState = Literal["on", "off", "none"]


def png(size: int, rgba: bytes) -> bytes:
    """Encode square RGBA pixels as a PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    stride = size * 4
    rows = b"".join(
        b"\0" + rgba[row * stride : (row + 1) * stride] for row in range(size)
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def dot(size: int, state: IconState) -> bytes:
    """
    The button's icon: a filled dot when the styles are on, a ring when off,
    a thin grey ring when no style matches. Edges are antialiased by 4x4
    supersampling.
    """
    line = size / 8
    outer = size / 2 - line / 2
    inner = 0.0 if state == "on" else outer - (line if state == "off" else line / 2)
    red, green, blue = GREY
    samples = 4
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            covered = sum(
                inner
                <= (
                    (x + (i + 0.5) / samples - size / 2) ** 2
                    + (y + (j + 0.5) / samples - size / 2) ** 2
                )
                ** 0.5
                <= outer
                for i in range(samples)
                for j in range(samples)
            )
            pixels += bytes((red, green, blue, round(255 * covered / samples**2)))
    return bytes(pixels)


def main() -> None:
    userstyles, remote, here, out = (Path(each) for each in sys.argv[1:5])
    (out / "styles").mkdir(parents=True)
    for each in ("apply.js", "background.js", "palette.js"):
        shutil.copy(here / each, out / each)
    palettes = flavors((userstyles / "lib" / "std" / "v1.less").read_text())
    # Files, not drawn by background.js: a service worker that throws while
    # it starts registers no listeners at all.
    (out / "icons").mkdir()
    for state in ("on", "off", "none"):
        for size in ICON_SIZES:
            (out / "icons" / f"{state}-{size}.png").write_bytes(
                png(size, dot(size, state))
            )

    entries: list[dict[str, object]] = []
    found = sorted(userstyles.glob("styles/*/catppuccin.user.less"))
    with (
        tempfile.TemporaryDirectory() as work,
        concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool,
    ):
        library = copied(userstyles / "lib", Path(work))
        done = pool.map(
            lambda style: build(style, remote, library, here / "live.js", palettes),
            found,
        )
        for path, built in zip(found, done, strict=True):
            name, style = path.parent.name, built.sections
            if built.statics:
                print(
                    f"static colours in {name}: {dict(built.statics)}", file=sys.stderr
                )
            payload = json.dumps(
                [
                    {
                        "rules": [[rule.kind, rule.value] for rule in each.rules],
                        "css": each.css,
                    }
                    for each in style
                ]
            )
            (out / "styles" / f"{name}.js").write_text(
                f"catppuccin({json.dumps(name)}, {payload}, {json.dumps(built.derived)});\n"
            )
            entries.extend(scripts(name, style))

    (out / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "Site Themes",
                "description": "Sites in the desk's colours, from Catppuccin's userstyles. Click to turn them off on a site.",
                "version": "2.0",
                # Fixes the id, which the theme host's manifest names.
                "key": KEY,
                "permissions": ["storage", "activeTab", "nativeMessaging"],
                "action": {
                    "default_title": "Site Themes has no style for this site",
                    "default_icon": {
                        str(size): f"icons/none-{size}.png" for size in ICON_SIZES
                    },
                },
                "background": {"service_worker": "background.js"},
                "content_scripts": entries,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
