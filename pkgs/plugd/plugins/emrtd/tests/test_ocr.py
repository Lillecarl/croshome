"""Finding the CAN on a photo of the card's front."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageFilter
from plugd_emrtd.ocr import Ocr, Word, can_candidates, find_can, word_from_box

pytestmark = pytest.mark.anyio

SPECIMEN = Path(__file__).parent / "data" / "specimen-se-id-2022.jpg"
SPECIMEN_CAN = "123456"


def word(text: str, left: int, top: int, width: int = 60, height: int = 30, conf: float = 90.0) -> Word:
    return Word(text, left, top, width, height, conf)


def test_the_digits_under_the_label_come_first() -> None:
    words = [
        word("820821-2384", 400, 300, 180),
        word("654321", 700, 200),
        word("CAN", 480, 450, 40, 20),
        word("123456", 470, 480, 160, 35),
    ]
    assert can_candidates(words) == ["123456", "654321"]


def test_digits_beside_or_above_the_label_do_not_count_as_under_it() -> None:
    words = [word("CAN", 480, 450, 40, 20), word("111111", 470, 380), word("222222", 900, 480)]
    assert can_candidates(words) == ["111111", "222222"]


def test_common_misreads_are_mapped_to_digits() -> None:
    words = [word("CAN", 480, 450, 40, 20), word("I23A5b", 470, 480), word("l2O4S6", 470, 600)]
    assert can_candidates(words) == ["120456"]


def test_numbers_with_other_lengths_or_letters_are_not_candidates() -> None:
    words = [word("XA0000002", 400, 300), word("12345", 400, 350), word("1234567", 400, 400), word("170", 400, 450)]
    assert can_candidates(words) == []


def test_a_turned_box_keeps_the_height_of_its_letters() -> None:
    turned = [(0.0, 0.0), (100.0, 17.6), (94.8, 47.1), (-5.2, 29.5)]
    word = word_from_box("123456", turned, 0.9)
    assert (word.left, word.top, word.width, word.height) == (-5, 0, 105, 30)


@pytest.fixture(scope="module")
def ocr() -> Ocr:
    return Ocr()


def _jpeg(image: Image.Image, quality: int = 85) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def _variants() -> dict[str, bytes]:
    base = Image.open(SPECIMEN)
    return {
        "as is": SPECIMEN.read_bytes(),
        "turned 4 degrees": _jpeg(base.rotate(4, expand=True, fillcolor="gray")),
        "turned -6 degrees": _jpeg(base.rotate(-6, expand=True, fillcolor="gray")),
        "turned 15 degrees": _jpeg(base.rotate(15, expand=True, fillcolor="gray")),
        "640 px wide": _jpeg(base.resize((640, 389))),
        "blurred": _jpeg(base.filter(ImageFilter.GaussianBlur(1.5))),
        "jpeg quality 30": _jpeg(base, quality=30),
        "card in a larger frame": _jpeg(_on_desk(base)),
    }


def _on_desk(card: Image.Image) -> Image.Image:
    desk = Image.new("RGB", (1600, 1200), "saddlebrown")
    desk.paste(card, (300, 280))
    return desk


@pytest.mark.parametrize(("name", "image"), _variants().items(), ids=list(_variants()))
async def test_finds_the_specimen_can(ocr: Ocr, name: str, image: bytes) -> None:
    candidates = await find_can(image, ocr)
    assert candidates[:1] == [SPECIMEN_CAN], name


async def test_an_image_without_a_card_gives_no_candidates(ocr: Ocr) -> None:
    assert await find_can(_jpeg(Image.new("RGB", (800, 600), "white")), ocr) == []
