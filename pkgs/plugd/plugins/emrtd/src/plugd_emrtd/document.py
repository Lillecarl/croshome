"""Opening a chip with CAN candidates and reading the files a verification needs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from plugd_emrtd.card import ApduError, Card, CardError
from plugd_emrtd.pace import Mapping, Password, parse_card_access, run_pace

MF: Final = b"\x3f\x00"
EF_CARD_ACCESS: Final = 0x011C
EMRTD_AID: Final = bytes.fromhex("A0000002471001")
WRONG_PASSWORD: Final = b"\x63\x00"
NOT_FOUND: Final = b"\x6a\x82"
#: The files read, by name. DG3 and DG4 (fingerprints, iris) need EAC terminal certificates we cannot get.
FILES: Final = {"EF.COM": 0x011E, "DG1": 0x0101, "DG2": 0x0102, "DG14": 0x010E, "EF.SOD": 0x011D}


class WrongCan(CardError):
    pass


@dataclass(frozen=True, slots=True)
class Document:
    can: str
    #: Raw file contents by name, as the chip stores them; EF.SOD signs the data groups' hashes.
    files: dict[str, bytes]


async def open_chip(card: Card, cans: list[str]) -> str:
    """Run PACE with each CAN in turn; return the one the chip accepts and leave *card* under secure messaging."""
    card.sm = None
    await card.transmit("select MF", b"\x00\xa4\x00\x0c", MF)
    infos = [i for i in parse_card_access(await card.read_file(EF_CARD_ACCESS)) if i.mapping is Mapping.GM]
    if not infos:
        raise CardError("the chip offers no PACE generic mapping this code supports")
    for can in cans:
        card.sm = None
        try:
            card.sm = await run_pace(card, infos[0], Password.can(can))
        except ApduError as exc:
            if exc.status != WRONG_PASSWORD:
                raise
            continue
        return can
    raise WrongCan(f"the chip accepted none of {len(cans)} candidates")


async def read_document(card: Card, cans: list[str]) -> Document:
    can = await open_chip(card, cans)
    await card.transmit("select eMRTD application", b"\x00\xa4\x04\x0c", EMRTD_AID)
    files: dict[str, bytes] = {}
    for name, fid in FILES.items():
        try:
            files[name] = await card.read_file(fid)
        except ApduError as exc:
            if exc.status != NOT_FOUND:
                raise
    return Document(can, files)
