"""Opening a chip with CAN or MRZ candidates and reading its files, against the simulated chip."""

from __future__ import annotations

import pytest
from chip import Chip
from plugd_emrtd import tlv
from plugd_emrtd.card import Card, CardError
from plugd_emrtd.document import WrongPassword, read_document
from plugd_emrtd.pace import Password

pytestmark = pytest.mark.anyio

COM = tlv.encode(0x60, tlv.encode(0x5F01, b"0108") + tlv.encode(0x5C, b"\x61\x75\x6e\x77"))
DG1 = tlv.encode(0x61, tlv.encode(0x5F1F, b"I<SWESPECIMEN" + b"<" * 77))
DG2 = tlv.encode(0x75, bytes(range(256)) * 40)
SOD = tlv.encode(0x77, b"\x30" + bytes(300))
FILES = {0x011E: COM, 0x0101: DG1, 0x0102: DG2, 0x011D: SOD}


CAN = Password.can("123456")
MRZ = Password.mrz("L898902C", "690806", "940623")
OTHER_MRZ = Password.mrz("L898902C", "690806", "950623")


async def test_the_first_candidate_that_opens_the_chip_wins() -> None:
    chip = Chip("123456", FILES)
    document = await read_document(Card(chip), [Password.can("654321"), CAN, Password.can("111111")])
    assert document.opened == 1
    assert chip.attempts == 2
    assert document.files == {"EF.COM": COM, "DG1": DG1, "DG2": DG2, "EF.SOD": SOD}


async def test_a_file_the_chip_lacks_is_left_out() -> None:
    document = await read_document(Card(Chip("123456", FILES)), [CAN])
    assert "DG14" not in document.files


async def test_no_candidate_fits() -> None:
    chip = Chip("123456", FILES)
    with pytest.raises(WrongPassword, match="2 candidates"):
        await read_document(Card(chip), [Password.can("000000"), Password.can("999999")])
    assert chip.attempts == 2


async def test_no_candidates_at_all() -> None:
    with pytest.raises(WrongPassword, match="0 candidates"):
        await read_document(Card(Chip("123456", FILES)), [])


async def test_pace_opens_with_the_mrz() -> None:
    document = await read_document(Card(Chip(MRZ, FILES)), [OTHER_MRZ, MRZ])
    assert document.opened == 1
    assert document.files["EF.SOD"] == SOD


async def test_a_chip_without_pace_opens_with_bac() -> None:
    chip = Chip(MRZ, FILES, pace=False)
    document = await read_document(Card(chip), [OTHER_MRZ, MRZ])
    assert document.opened == 1
    assert chip.attempts == 2
    assert document.files == {"EF.COM": COM, "DG1": DG1, "DG2": DG2, "EF.SOD": SOD}


async def test_bac_skips_a_can_and_reports_the_mrz_index() -> None:
    document = await read_document(Card(Chip(MRZ, FILES, pace=False)), [CAN, MRZ])
    assert document.opened == 1


async def test_bac_with_no_fitting_mrz_is_a_wrong_password() -> None:
    with pytest.raises(WrongPassword, match="1 candidates"):
        await read_document(Card(Chip(MRZ, FILES, pace=False)), [OTHER_MRZ])


async def test_a_can_alone_cannot_open_a_bac_chip() -> None:
    with pytest.raises(CardError, match="BAC needs the MRZ"):
        await read_document(Card(Chip(MRZ, FILES, pace=False)), [CAN])
