"""Finding the CAN on a photo of a card's front, with tesseract.

Swedish cards since 2022 print the CAN as six digits under a "CAN" label.
The result is a ranked list of candidates, not an answer: PACE tells a
wrong CAN apart at once (status 6300), and Polisen states the card sets
no limit on wrong attempts, so the caller tries them in order.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Final

import anyio
from PIL import Image, ImageOps

#: Replaced with the store path at build time.
TESSERACT: Final = "@tesseract@"
CAN_LENGTH: Final = 6
LABEL: Final = "CAN"
#: Characters tesseract gives for digits in this font, from the specimen and photos of it.
MISREADS: Final = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "i": "1", "|": "1",
                                 "Z": "2", "z": "2", "S": "5", "s": "5", "b": "6", "G": "6", "B": "8"})  # fmt: skip
#: A word needs this many real digits before misreads are mapped, so that ordinary words stay words.
MIN_DIGITS: Final = 3
#: How far below the label, in label heights, the digits may start.
BELOW_LIMIT: Final = 4.0
#: Tesseract reads blurred and turned specimens at this width, and misses them at 1000 px.
OCR_WIDTH: Final = 2000
#: Turns tried, in order; a hand-held card is rarely straight. Tesseract is uneven across
#: angles (a specimen turned 6 degrees reads at 2, 3, 4, 6 and 8 degrees back, not at 5).
ANGLES: Final = (0, -3, 3, -6, 6)


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float


def parse_tsv(tsv: str) -> list[Word]:
    """Words from tesseract's TSV output; rows other than words (level 5) are dropped."""
    words: list[Word] = []
    for line in tsv.splitlines()[1:]:
        fields = line.split("\t")
        if len(fields) < 12 or fields[0] != "5" or not fields[11].strip():
            continue
        words.append(Word(fields[11].strip(), *(int(f) for f in fields[6:10]), float(fields[10])))
    return words


def as_can(text: str) -> str | None:
    """*text* as a CAN, with misreads mapped, or ``None``."""
    if len(text) != CAN_LENGTH or sum(c.isdigit() for c in text) < MIN_DIGITS:
        return None
    digits = text.translate(MISREADS)
    return digits if re.fullmatch(r"\d{6}", digits) else None


def _under(label: Word, candidate: Word) -> float | None:
    """How far below *label* the candidate sits, in label heights, if it sits under it at all."""
    gap = candidate.top - (label.top + label.height)
    overlaps = candidate.left < label.left + label.width * 3 and candidate.left + candidate.width > label.left
    if gap < -label.height / 2 or not overlaps:
        return None
    distance = gap / max(label.height, 1)
    return distance if distance <= BELOW_LIMIT else None


def _numbers(words: list[Word]) -> list[tuple[Word, str]]:
    return [(w, can) for w in words if (can := as_can(w.text)) is not None]


def _under_label(words: list[Word]) -> list[str]:
    """The CANs under a "CAN" label, nearest first."""
    numbers = _numbers(words)
    under: list[tuple[float, str]] = []
    for label in (w for w in words if w.text.upper().strip(":") == LABEL):
        for candidate, can in numbers:
            if (distance := _under(label, candidate)) is not None:
                under.append((distance, can))
    return [can for _distance, can in sorted(under)]


def _tallest_first(numbers: list[tuple[Word, str]]) -> list[str]:
    """The CAN has the largest digits on the card."""
    return [can for _word, can in sorted(numbers, key=lambda n: (-n[0].height, n[0].top, n[0].left))]


def can_candidates(words: list[Word]) -> list[str]:
    """The CANs in *words*, best first: the digits under a "CAN" label, then the rest, tallest first."""
    return list(dict.fromkeys(_under_label(words) + _tallest_first(_numbers(words))))


def prepare(image: bytes) -> Image.Image:
    """Grey, full contrast and :data:`OCR_WIDTH` wide."""
    with Image.open(io.BytesIO(image)) as opened:
        grey = ImageOps.autocontrast(ImageOps.grayscale(ImageOps.exif_transpose(opened)))
    scale = OCR_WIDTH / grey.width
    return grey.resize((OCR_WIDTH, round(grey.height * scale)), Image.Resampling.LANCZOS)


async def _ocr(image: Image.Image) -> list[Word]:
    png = io.BytesIO()
    image.save(png, format="PNG")
    result = await anyio.run_process(
        [TESSERACT, "stdin", "stdout", "--psm", "11", "-l", "eng", "tsv"], input=png.getvalue(), check=True
    )
    return parse_tsv(result.stdout.decode())


async def find_can(image: bytes) -> list[str]:
    """CAN candidates in a photo (JPEG, PNG or any format Pillow reads), best first."""
    prepared = await anyio.to_thread.run_sync(prepare, image)
    # Without the label, a straight pass can hold only the personal number's
    # first half; the turned passes may still find the CAN, so all run.
    seen: list[tuple[Word, str]] = []
    for angle in ANGLES:
        turned = prepared if angle == 0 else prepared.rotate(angle, expand=True, fillcolor=255)
        words = await _ocr(turned)
        if anchored := _under_label(words):
            return list(dict.fromkeys(anchored + _tallest_first(seen + _numbers(words))))
        seen += _numbers(words)
    return list(dict.fromkeys(_tallest_first(seen)))
