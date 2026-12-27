"""Decoding the holder's details from DG1, DG2 and DG7, on ICAO specimen data only."""

from __future__ import annotations

import datetime
import io
import struct

import pytest
from PIL import Image
from plugd_emrtd import tlv
from plugd_emrtd.holder import Sex, decode, face_image, parse_mrz, personal_number, signature_image

TODAY = datetime.date(2026, 6, 1)
#: ICAO 9303-5 appendix: the TD1 specimen.
TD1 = "I<UTOD231458907<<<<<<<<<<<<<<<7408122F1204159UTO<<<<<<<<<<<6ERIKSSON<<ANNA<MARIA<<<<<<<<<<"
#: ICAO 9303-4 appendix: the TD3 specimen.
TD3 = "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<L898902C36UTO7408122F1204159ZE184226B<<<<<10"
#: Wikipedia's example personnummer, Luhn-valid and nobody's.
SPECIMEN_PNR = "8112289874"


def dg1(mrz: str) -> bytes:
    return tlv.encode(0x61, tlv.encode(0x5F1F, mrz.encode()))


def picture(fmt: str, mode: str = "RGB") -> bytes:
    out = io.BytesIO()
    Image.new(mode, (24, 32), "gray").save(out, fmt)
    return out.getvalue()


def iso19794_5(image: bytes) -> bytes:
    """A facial record with one face, no feature points, and *image* as its data."""
    info = struct.pack(">IHBBB3sH3s3s", 20 + 12 + len(image), 0, 0, 0, 0, b"\0\0\0", 0, b"\0\0\0", b"\0\0\0")
    image_info = struct.pack(">BBHHBBHH", 1, 0, 24, 32, 1, 2, 0, 0)
    record = info + image_info + image
    return b"FAC\0" + b"010\0" + struct.pack(">IH", 14 + len(record), 1) + record


def dg2(block: bytes, tag: int = 0x5F2E) -> bytes:
    header = tlv.encode(0xA1, tlv.encode(0x80, b"\x01\x01"))
    bit = tlv.encode(0x7F60, header + tlv.encode(tag, block))
    return tlv.encode(0x75, tlv.encode(0x7F61, tlv.encode(0x02, b"\x01") + bit))


def dg7(image: bytes) -> bytes:
    return tlv.encode(0x67, tlv.encode(0x02, b"\x01") + tlv.encode(0x5F43, image))


def is_jpeg(data: bytes) -> bool:
    return data.startswith(b"\xff\xd8\xff") and Image.open(io.BytesIO(data)).format == "JPEG"


def test_td1() -> None:
    mrz = parse_mrz(dg1(TD1), TODAY)
    assert (mrz.document_type, mrz.issuer, mrz.document_number) == ("I", "UTO", "D23145890")
    assert (mrz.surname, mrz.given_names) == ("ERIKSSON", "ANNA MARIA")
    assert (mrz.nationality, mrz.sex) == ("UTO", Sex.FEMALE)
    assert (mrz.birth, mrz.expiry) == ("1974-08-12", "2012-04-15")
    assert mrz.optional == ("", "")


def test_td3() -> None:
    mrz = parse_mrz(dg1(TD3), TODAY)
    assert (mrz.document_type, mrz.issuer, mrz.document_number) == ("P", "UTO", "L898902C3")
    assert (mrz.surname, mrz.given_names) == ("ERIKSSON", "ANNA MARIA")
    assert (mrz.birth, mrz.expiry, mrz.sex) == ("1974-08-12", "2012-04-15", Sex.FEMALE)
    assert mrz.optional == ("ZE184226B",)


def test_td1_long_document_number_continues_in_the_optional_data() -> None:
    line1 = "I<UTOD23145890<AB12" + "<" * 11
    mrz = parse_mrz(dg1(line1 + TD1[30:]), TODAY)
    assert mrz.document_number == "D23145890AB1"
    assert mrz.optional == ("", "")


def test_a_birth_year_after_today_is_last_century() -> None:
    line2 = "2701015M3501017UTO<<<<<<<<<<<6"
    mrz = parse_mrz(dg1(TD1[:30] + line2 + TD1[60:]), TODAY)
    assert (mrz.birth, mrz.expiry, mrz.sex) == ("1927-01-01", "2035-01-01", Sex.MALE)


def test_an_unknown_birth_day_stays_as_written() -> None:
    line2 = "74<<<<2<1204159UTO<<<<<<<<<<<6"
    mrz = parse_mrz(dg1(TD1[:30] + line2 + TD1[60:]), TODAY)
    assert mrz.birth == "74<<<<"
    assert mrz.sex is Sex.UNSPECIFIED


def test_a_mrz_of_the_wrong_length_is_refused() -> None:
    with pytest.raises(ValueError, match="length"):
        parse_mrz(dg1(TD1[:80]), TODAY)
    with pytest.raises(ValueError, match="5F1F"):
        parse_mrz(tlv.encode(0x61, b""), TODAY)


def test_swedish_personal_number_from_the_optional_data() -> None:
    assert personal_number("SWE", (SPECIMEN_PNR, "")) == "811228-9874"
    assert personal_number("SWE", ("", "19" + SPECIMEN_PNR)) == "19811228-9874"
    assert personal_number("SWE", ("8112289875", "")) is None
    assert personal_number("UTO", (SPECIMEN_PNR, "")) is None


@pytest.mark.parametrize("fmt", ["JPEG2000", "JPEG"])
def test_face_from_a_19794_5_record(fmt: str) -> None:
    assert is_jpeg(face_image(dg2(iso19794_5(picture(fmt)))))


def test_face_in_a_constructed_data_block_is_found_by_its_magic() -> None:
    block = tlv.encode(0xA1, b"\x00" * 7) + picture("JPEG2000")
    assert is_jpeg(face_image(dg2(block, tag=0x7F2E)))


def test_a_face_without_an_image_is_refused() -> None:
    with pytest.raises(ValueError, match="image"):
        face_image(dg2(b"\x00" * 40, tag=0x7F2E))


def test_grey_signature_becomes_jpeg() -> None:
    data = signature_image(dg7(picture("JPEG2000", "L")))
    assert is_jpeg(data)


def test_decode_keeps_what_parses() -> None:
    files = {"DG1": dg1(TD1), "DG2": b"\x75\x01\x00", "DG7": dg7(picture("JPEG"))}
    holder = decode(files, TODAY)
    assert holder.mrz is not None
    assert holder.mrz.surname == "ERIKSSON"
    assert holder.face is None
    assert holder.signature is not None
    assert [problem.split(":")[0] for problem in holder.problems] == ["DG2"]


def test_decode_without_files() -> None:
    holder = decode({}, TODAY)
    assert (holder.mrz, holder.face, holder.signature, holder.problems) == (None, None, None, ())
