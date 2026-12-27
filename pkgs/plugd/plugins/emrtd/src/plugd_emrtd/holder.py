"""The holder's details as a person reads them: the MRZ from DG1, the face from DG2, the signature from DG7.

Chips store pictures as JPEG or JPEG 2000. Webviews often cannot show
JPEG 2000, so every picture leaves here as JPEG.
"""

from __future__ import annotations

import datetime
import io
import struct
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from PIL import Image

from plugd_emrtd import tlv

JPEG: Final = b"\xff\xd8\xff"
#: JP2 file signature box, and the start of a bare JPEG 2000 codestream.
JPEG2000: Final = (b"\x00\x00\x00\x0cjP  \r\n\x87\n", b"\xff\x4f\xff\x51")
FACE_RECORD: Final = b"FAC\0"
#: ISO 19794-5: general header, facial information, one feature point, image information.
GENERAL_HEADER: Final = 14
FACIAL_INFO: Final = 20
FEATURE_POINT: Final = 8
IMAGE_INFO: Final = 12
JPEG_QUALITY: Final = 90


class Sex(StrEnum):
    FEMALE = "F"
    MALE = "M"
    UNSPECIFIED = "X"


@dataclass(frozen=True, slots=True)
class Mrz:
    document_type: str
    #: Issuing state or organisation, ICAO three-letter code.
    issuer: str
    document_number: str
    surname: str
    given_names: str
    nationality: str
    #: ``YYYY-MM-DD``, or the six characters as written when a part is unknown.
    birth: str
    sex: Sex
    expiry: str
    #: Optional data fields, fillers removed: two on TD1, one on TD2 and TD3.
    optional: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Holder:
    mrz: Mrz | None
    #: JPEG.
    face: bytes | None
    #: JPEG.
    signature: bytes | None
    #: Why a part is missing: names the data group and the structural fault, never its content.
    problems: tuple[str, ...]


def _field(text: str) -> str:
    return text.replace("<", " ").strip()


def _date(yymmdd: str, *, birth: bool, today: datetime.date) -> str:
    if not yymmdd.isdigit():
        return yymmdd
    year = 2000 + int(yymmdd[:2])
    if birth and year > today.year:
        year -= 100
    try:
        return datetime.date(year, int(yymmdd[2:4]), int(yymmdd[4:6])).isoformat()
    except ValueError:
        return yymmdd


def _name(text: str) -> tuple[str, str]:
    surname, _, given = text.partition("<<")
    return _field(surname), _field(given)


def _sex(char: str) -> Sex:
    return Sex(char) if char in ("F", "M") else Sex.UNSPECIFIED


def parse_mrz(dg1: bytes, today: datetime.date) -> Mrz:
    """The MRZ in DG1. Check digits go unchecked: Passive Authentication covers DG1 whole."""
    outer = tlv.find(dg1, 0x61)
    raw = tlv.find(outer if outer is not None else b"", 0x5F1F)
    if raw is None:
        raise ValueError("no MRZ (tag 5F1F)")
    try:
        mrz = raw.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("MRZ is not ASCII") from None
    match len(mrz):
        case 90:
            line1, line2, line3 = mrz[:30], mrz[30:60], mrz[60:]
            number, optional1 = line1[5:14], line1[15:30]
            if line1[14] == "<":
                rest, _, optional1 = optional1.partition("<")
                number += rest[:-1]
            surname, given = _name(line3)
            return Mrz(
                document_type=_field(line1[:2]),
                issuer=_field(line1[2:5]),
                document_number=_field(number),
                surname=surname,
                given_names=given,
                nationality=_field(line2[15:18]),
                birth=_date(line2[:6], birth=True, today=today),
                sex=_sex(line2[7]),
                expiry=_date(line2[8:14], birth=False, today=today),
                optional=(_field(optional1), _field(line2[18:29])),
            )
        case 72 | 88:
            width = len(mrz) // 2
            line1, line2 = mrz[:width], mrz[width:]
            surname, given = _name(line1[5:])
            return Mrz(
                document_type=_field(line1[:2]),
                issuer=_field(line1[2:5]),
                document_number=_field(line2[:9]),
                surname=surname,
                given_names=given,
                nationality=_field(line2[10:13]),
                birth=_date(line2[13:19], birth=True, today=today),
                sex=_sex(line2[20]),
                expiry=_date(line2[21:27], birth=False, today=today),
                optional=(_field(line2[28 : width - 2 if width == 44 else width - 1]),),
            )
        case length:
            raise ValueError(f"MRZ of length {length}: neither TD1 (90), TD2 (72) nor TD3 (88)")


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def personal_number(issuer: str, optional: tuple[str, ...]) -> str | None:
    """A Swedish personnummer from the optional data that holds one: ``YYMMDD-XXXX`` or ``YYYYMMDD-XXXX``."""
    if issuer != "SWE":
        return None
    for field in optional:
        if len(field) in (10, 12) and field.isdigit() and _luhn(field[-10:]):
            return f"{field[:-4]}-{field[-4:]}"
    return None


def _to_jpeg(data: bytes) -> bytes:
    if data.startswith(JPEG):
        return data
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        converted = image if image.mode in ("L", "RGB") else image.convert("RGB")
        out = io.BytesIO()
        converted.save(out, "JPEG", quality=JPEG_QUALITY)
        return out.getvalue()


def _find_image(data: bytes) -> bytes:
    starts = [at for magic in (JPEG, *JPEG2000) if (at := data.find(magic)) >= 0]
    if not starts:
        raise ValueError("no JPEG or JPEG 2000 image")
    return data[min(starts) :]


def _face_record(block: bytes) -> bytes:
    """The image in an ISO 19794-5 facial record: the first face only."""
    at = GENERAL_HEADER
    if len(block) < at + FACIAL_INFO + IMAGE_INFO:
        raise ValueError("facial record shorter than its headers")
    length, points = struct.unpack_from(">IH", block, at)
    image_at = at + FACIAL_INFO + points * FEATURE_POINT + IMAGE_INFO
    return block[image_at : at + length]


def face_image(dg2: bytes) -> bytes:
    """The holder's face from DG2, as JPEG."""
    outer = tlv.find(dg2, 0x75)
    group = tlv.find(outer if outer is not None else b"", 0x7F61)
    bit = tlv.find(group if group is not None else b"", 0x7F60)
    if bit is None:
        raise ValueError("no biometric information template (7F61/7F60)")
    objects = {o.tag: o.value for o in tlv.parse(bit)}
    block = objects.get(0x5F2E, objects.get(0x7F2E))
    if block is None:
        raise ValueError("no biometric data block (5F2E/7F2E)")
    image = _face_record(block) if block.startswith(FACE_RECORD) else _find_image(block)
    return _to_jpeg(_find_image(image))


def signature_image(dg7: bytes) -> bytes:
    """The holder's displayed signature from DG7, as JPEG."""
    outer = tlv.find(dg7, 0x67)
    image = tlv.find(outer if outer is not None else b"", 0x5F43)
    if image is None:
        raise ValueError("no displayed signature (5F43)")
    return _to_jpeg(_find_image(image))


def decode(files: dict[str, bytes], today: datetime.date) -> Holder:
    """Every part that decodes. Never raises: a part that fails is missing, with the reason in ``problems``."""
    problems: list[str] = []
    mrz: Mrz | None = None
    face: bytes | None = None
    signature: bytes | None = None
    if (dg1 := files.get("DG1")) is not None:
        try:
            mrz = parse_mrz(dg1, today)
        except ValueError as exc:
            problems.append(f"DG1: {exc}")
    if (dg2 := files.get("DG2")) is not None:
        try:
            face = face_image(dg2)
        except (ValueError, OSError, struct.error, Image.DecompressionBombError) as exc:
            problems.append(f"DG2: {exc}")
    if (dg7 := files.get("DG7")) is not None:
        try:
            signature = signature_image(dg7)
        except (ValueError, OSError, struct.error, Image.DecompressionBombError) as exc:
            problems.append(f"DG7: {exc}")
    return Holder(mrz, face, signature, tuple(problems))
