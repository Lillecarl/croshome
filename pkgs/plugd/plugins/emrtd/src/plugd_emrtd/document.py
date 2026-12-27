"""Opening a chip with CAN or MRZ candidates and reading the files a verification needs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from plugd_emrtd.bac import run_bac
from plugd_emrtd.card import ApduError, Card, CardError
from plugd_emrtd.pace import PASSWORD_MRZ, Mapping, PaceInfo, Password, parse_card_access, run_pace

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


async def read_document(card: Card, passwords: list[Password]) -> Document:
    opened = await open_chip(card, passwords)
    await card.transmit("select eMRTD application", b"\x00\xa4\x04\x0c", EMRTD_AID)
    files: dict[str, bytes] = {}
    for name, fid in FILES.items():
        try:
            files[name] = await card.read_file(fid)
        except ApduError as exc:
            if exc.status != NOT_FOUND:
                raise
    return Document(opened, files)
