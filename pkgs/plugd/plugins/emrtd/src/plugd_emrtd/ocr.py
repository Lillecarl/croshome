"""Finding the CAN on a photo of a card's front, with PP-OCRv5 on ncnn (through RapidOCR).

Swedish cards since 2022 print the CAN as six digits under a "CAN" label.
The result is a ranked list of candidates, not an answer: PACE tells a
wrong CAN apart at once (status 6300), and Polisen states the card sets
no limit on wrong attempts, so the caller tries them in order.
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import anyio
from PIL import Image, ImageOps
from rapidocr import EngineType, RapidOCR

if TYPE_CHECKING:
    from collections.abc import Sequence

#: Replaced with the ncnn model directory at build time.
MODELS: Final = Path("@models@")
CAN_LENGTH: Final = 6
LABEL: Final = "CAN"
#: Characters OCR may give for digits in this font.
MISREADS: Final = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "i": "1", "|": "1",
                                 "Z": "2", "z": "2", "S": "5", "s": "5", "b": "6", "G": "6", "B": "8"})  # fmt: skip
#: A word needs this many real digits before misreads are mapped, so that ordinary words stay words.
MIN_DIGITS: Final = 3
#: How far below the label, in label heights, the digits may start.
BELOW_LIMIT: Final = 4.0


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float


def as_can(text: str) -> str | None:
    """*text* as a CAN, with spaces dropped and misreads mapped, or ``None``."""
    text = text.replace(" ", "")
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


def word_from_box(text: str, box: Sequence[Sequence[float]], conf: float) -> Word:
    """A :class:`Word` from a detected quadrilateral: top-left, top-right, bottom-right, bottom-left.

    The height is the quadrilateral's own: on a turned card the bounding box
    of a long line is taller than its letters, and the CAN is found by height.
    """
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = box
    xs, ys = (x0, x1, x2, x3), (y0, y1, y2, y3)
    height = (math.dist((x0, y0), (x3, y3)) + math.dist((x1, y1), (x2, y2))) / 2
    left, top = min(xs), min(ys)
    return Word(text, round(left), round(top), round(max(xs) - left), round(height), conf)


def load_image(image: bytes) -> Image.Image:
    with Image.open(io.BytesIO(image)) as opened:
        return ImageOps.exif_transpose(opened).convert("RGB")


class Ocr:
    """PP-OCRv5 mobile text detection and recognition on ncnn.

    One instance is not thread safe; :func:`find_can` holds :attr:`lock` around each call.
    """

    def __init__(self, threads: int = 2, use_gpu: bool = False, models: Path = MODELS) -> None:
        self._engine = RapidOCR(
            params={
                "Global.use_cls": False,
                "Global.log_level": "warning",
                "Cls.engine_type": EngineType.NCNN,
                "Cls.model_path": str(models / "cls.ncnn.param"),
                "Det.engine_type": EngineType.NCNN,
                "Det.model_path": str(models / "det.ncnn.param"),
                "Rec.engine_type": EngineType.NCNN,
                "Rec.model_path": str(models / "rec.ncnn.param"),
                "Rec.rec_keys_path": str(models / "dict.txt"),
                "EngineConfig.ncnn.num_threads": threads,
                "EngineConfig.ncnn.use_vulkan": use_gpu,
            }
        )
        self.lock = anyio.Lock()

    def words(self, image: Image.Image) -> list[Word]:
        out = self._engine(image)
        if out.boxes is None or out.txts is None or out.scores is None:
            return []
        return [word_from_box(t, b.tolist(), s) for t, b, s in zip(out.txts, out.boxes, out.scores, strict=True)]


async def find_can(image: bytes, ocr: Ocr) -> list[str]:
    """CAN candidates in a photo (JPEG, PNG or any format Pillow reads), best first."""
    loaded = await anyio.to_thread.run_sync(load_image, image)
    async with ocr.lock:
        words = await anyio.to_thread.run_sync(ocr.words, loaded)
    return can_candidates(words)
