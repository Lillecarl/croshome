"""Opening a chip with CAN candidates and reading its files, against the simulated chip."""

from __future__ import annotations

import pytest
from chip import Chip
from plugd_emrtd import tlv
from plugd_emrtd.card import Card
from plugd_emrtd.document import WrongCan, read_document

pytestmark = pytest.mark.anyio

COM = tlv.encode(0x60, tlv.encode(0x5F01, b"0108") + tlv.encode(0x5C, b"\x61\x75\x6e\x77"))
DG1 = tlv.encode(0x61, tlv.encode(0x5F1F, b"I<SWESPECIMEN" + b"<" * 77))
DG2 = tlv.encode(0x75, bytes(range(256)) * 40)
SOD = tlv.encode(0x77, b"\x30" + bytes(300))
FILES = {0x011E: COM, 0x0101: DG1, 0x0102: DG2, 0x011D: SOD}


async def test_the_first_candidate_that_opens_the_chip_wins() -> None:
    chip = Chip("123456", FILES)
    document = await read_document(Card(chip), ["654321", "123456", "111111"])
    assert document.can == "123456"
    assert chip.attempts == 2
    assert document.files == {"EF.COM": COM, "DG1": DG1, "DG2": DG2, "EF.SOD": SOD}


async def test_a_file_the_chip_lacks_is_left_out() -> None:
    document = await read_document(Card(Chip("123456", FILES)), ["123456"])
    assert "DG14" not in document.files


async def test_no_candidate_fits() -> None:
    chip = Chip("123456", FILES)
    with pytest.raises(WrongCan, match="2 candidates"):
        await read_document(Card(chip), ["000000", "999999"])
    assert chip.attempts == 2


async def test_no_candidates_at_all() -> None:
    with pytest.raises(WrongCan, match="0 candidates"):
        await read_document(Card(Chip("123456", FILES)), [])
