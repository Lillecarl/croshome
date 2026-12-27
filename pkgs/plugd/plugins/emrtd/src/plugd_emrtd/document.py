"""Opening a chip with CAN or MRZ candidates and reading the files a verification needs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from plugd_emrtd.bac import run_bac
from plugd_emrtd.ca import parse_dg14, run_ca
from plugd_emrtd.card import ApduError, Card, CardError
from plugd_emrtd.pace import PASSWORD_MRZ, Mapping, PaceInfo, Password, parse_card_access, run_pace
from plugd_emrtd.passive import Check, State, Step

MF: Final = b"\x3f\x00"
EF_CARD_ACCESS: Final = 0x011C
EMRTD_AID: Final = bytes.fromhex("A0000002471001")
WRONG_PASSWORD: Final = b"\x63\x00"
NOT_FOUND: Final = b"\x6a\x82"
#: How chips without PACE answer the select of MF or EF.CardAccess: not found, bad parameters, no such command.
NO_CARD_ACCESS: Final = frozenset({NOT_FOUND, b"\x6a\x86", b"\x6d\x00"})
#: How chips refuse a BAC external authenticate with keys from the wrong MRZ.
BAC_REFUSED: Final = frozenset({WRONG_PASSWORD, b"\x69\x82"})
#: The files read, by name. DG3 and DG4 (fingerprints, iris) need EAC terminal certificates we cannot get.
FILES: Final = {"EF.COM": 0x011E, "DG1": 0x0101, "DG2": 0x0102, "DG7": 0x0107, "DG14": 0x010E, "EF.SOD": 0x011D}


class WrongPassword(CardError):
    pass


@dataclass(frozen=True, slots=True)
class Document:
    #: Index of the password that opened the chip, in the list the read was given.
    opened: int
    #: Raw file contents by name, as the chip stores them; EF.SOD signs the data groups' hashes.
    files: dict[str, bytes]
    #: Chip Authentication's outcome. A pass counts only if Passive Authentication passes DG14 too.
    chip: Check


async def _pace_infos(card: Card) -> list[PaceInfo]:
    """The PACE generic mapping protocols EF.CardAccess offers; none for a chip without the file."""
    try:
        await card.transmit("select MF", b"\x00\xa4\x00\x0c", MF)
        access = await card.read_file(EF_CARD_ACCESS)
    except ApduError as exc:
        if exc.status not in NO_CARD_ACCESS:
            raise
        return []
    return [i for i in parse_card_access(access) if i.mapping is Mapping.GM]


async def open_chip(card: Card, passwords: list[Password]) -> int:
    """Open the chip with each password in turn and leave *card* under secure messaging.

    PACE runs when EF.CardAccess offers it; otherwise BAC, which takes
    only MRZ passwords. Returns the index of the password that worked.
    """
    card.sm = None
    infos = await _pace_infos(card)
    if infos:
        for index, password in enumerate(passwords):
            card.sm = None
            try:
                card.sm = await run_pace(card, infos[0], password)
            except ApduError as exc:
                if exc.status != WRONG_PASSWORD:
                    raise
                continue
            return index
        raise WrongPassword(f"the chip accepted none of {len(passwords)} candidates")
    mrz = [(index, p) for index, p in enumerate(passwords) if p.reference == PASSWORD_MRZ]
    if not mrz:
        raise CardError("the chip offers no PACE, and BAC needs the MRZ")
    await card.transmit("select eMRTD application", b"\x00\xa4\x04\x0c", EMRTD_AID)
    for index, password in mrz:
        card.sm = None
        try:
            card.sm = await run_bac(card, password)
        except ApduError as exc:
            if exc.status not in BAC_REFUSED:
                raise
            continue
        return index
    raise WrongPassword(f"the chip accepted none of {len(mrz)} candidates")


async def _read(card: Card, fid: int) -> bytes | None:
    try:
        return await card.read_file(fid)
    except ApduError as exc:
        if exc.status != NOT_FOUND:
            raise
        return None


async def authenticate_chip(card: Card, dg14: bytes | None) -> Check:
    """Run Chip Authentication with DG14's key and prove it with one answer under the new keys.

    On a failure the chip's secure messaging is gone; the caller opens it again.
    """
    if dg14 is None:
        return Check(Step.CHIP, State.SKIPPED, "no DG14: the chip offers no Chip Authentication")
    try:
        key = parse_dg14(dg14)
    except ValueError as exc:
        return Check(Step.CHIP, State.SKIPPED, str(exc))
    try:
        card.sm = await run_ca(card, key)
    except CardError as exc:
        return Check(Step.CHIP, State.FAIL, f"the chip refused Chip Authentication: {exc}")
    try:
        await card.transmit("select eMRTD application", b"\x00\xa4\x04\x0c", EMRTD_AID)
    except CardError:
        return Check(Step.CHIP, State.FAIL, "the chip does not hold the private key of DG14's public key")
    return Check(Step.CHIP, State.PASS, f"{key.curve.name}, {'3DES' if key.des3 else f'AES-{key.key_length * 8}'}")


async def read_document(card: Card, passwords: list[Password]) -> Document:
    """Open the chip, authenticate it with DG14, then read every file under the keys that proved it."""
    opened = await open_chip(card, passwords)
    await card.transmit("select eMRTD application", b"\x00\xa4\x04\x0c", EMRTD_AID)
    files: dict[str, bytes] = {}
    if (dg14 := await _read(card, FILES["DG14"])) is not None:
        files["DG14"] = dg14
    chip = await authenticate_chip(card, dg14)
    if chip.state is State.FAIL:
        await open_chip(card, [passwords[opened]])
        await card.transmit("select eMRTD application", b"\x00\xa4\x04\x0c", EMRTD_AID)
    for name, fid in FILES.items():
        if name not in files and (data := await _read(card, fid)) is not None:
            files[name] = data
    return Document(opened, files, chip)
