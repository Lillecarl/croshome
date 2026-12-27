"""Chip Authentication against the simulated chip: a genuine chip, a clone, BAC with 3DES, DG14 shapes."""

from __future__ import annotations

import pytest
from chip import CA_3DES, CA_KEY, CURVE, Chip, dg14
from plugd_emrtd import ec, tlv
from plugd_emrtd.ca import parse_dg14
from plugd_emrtd.card import Card
from plugd_emrtd.document import read_document
from plugd_emrtd.pace import Password
from plugd_emrtd.passive import State, Step
from test_document import COM, DG1, DG2, SOD

pytestmark = pytest.mark.anyio

MRZ = Password.mrz("L898902C", "690806", "940623")


def files(dg14_file: bytes) -> dict[int, bytes]:
    return {0x011E: COM, 0x0101: DG1, 0x0102: DG2, 0x010E: dg14_file, 0x011D: SOD}


def test_dg14_names_the_protocol_the_curve_and_the_key() -> None:
    key = parse_dg14(dg14())
    assert (key.key_length, key.key_id, key.curve, key.des3) == (32, None, CURVE, False)
    assert key.public == CURVE.multiply(CA_KEY, CURVE.generator)
    assert parse_dg14(dg14(oid=CA_3DES)).des3


def test_a_named_curve_works_too() -> None:
    key = parse_dg14(dg14(curve=ec.BRAINPOOL_P256R1))
    assert key.curve is ec.BRAINPOOL_P256R1


@pytest.mark.parametrize(
    ("dg14_file", "message"),
    [
        (tlv.encode(0x6E, b""), "no SecurityInfos"),
        (tlv.encode(0x6E, tlv.encode(0x31, b"")), "no ECDH Chip Authentication"),
    ],
)
def test_a_dg14_without_chip_authentication_is_refused(dg14_file: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_dg14(dg14_file)


async def test_a_genuine_chip_passes_and_every_file_is_read_under_its_keys() -> None:
    chip = Chip("123456", files(dg14()))
    document = await read_document(Card(chip), [Password.can("123456")])
    assert chip.chip_authenticated
    assert (document.chip.step, document.chip.state) == (Step.CHIP, State.PASS)
    assert document.chip.detail == "brainpoolP384r1, AES-256"
    assert set(document.files) == {"EF.COM", "DG1", "DG2", "DG14", "EF.SOD"}


async def test_a_clone_fails_and_the_files_are_still_read() -> None:
    chip = Chip("123456", files(dg14()), ca_key=CA_KEY + 1)
    document = await read_document(Card(chip), [Password.can("123456")])
    assert document.chip.state is State.FAIL
    assert "private key" in document.chip.detail
    assert document.files["DG1"] == DG1


async def test_bac_and_3des_chip_authentication() -> None:
    chip = Chip(MRZ, files(dg14(oid=CA_3DES)), pace=False)
    document = await read_document(Card(chip), [MRZ])
    assert document.chip.state is State.PASS
    assert document.chip.detail == "brainpoolP384r1, 3DES"
    assert document.files["DG2"] == DG2


async def test_without_dg14_chip_authentication_is_skipped() -> None:
    chip = Chip("123456", {0x011E: COM, 0x0101: DG1, 0x0102: DG2, 0x011D: SOD})
    document = await read_document(Card(chip), [Password.can("123456")])
    assert document.chip.state is State.SKIPPED
    assert not chip.chip_authenticated
