"""BER-TLV, as far as ICAO 9303 uses it: tags of one to three bytes, definite lengths."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Tlv:
    tag: int
    value: bytes
    #: The whole object, tag and length included: MACs cover it as sent.
    raw: bytes


def encode_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    body = length.to_bytes((length.bit_length() + 7) // 8)
    return bytes([0x80 | len(body)]) + body


def encode(tag: int, value: bytes) -> bytes:
    return tag.to_bytes((tag.bit_length() + 7) // 8 or 1) + encode_length(len(value)) + value


def header(data: bytes, offset: int = 0) -> tuple[int, int, int]:
    """Parse the tag and length at *offset*; return the tag, the value's offset and its length."""
    try:
        return _header(data, offset)
    except IndexError:
        raise ValueError(f"BER header truncated at {offset}") from None


def _header(data: bytes, offset: int) -> tuple[int, int, int]:
    start = offset
    tag = data[offset]
    offset += 1
    if tag & 0x1F == 0x1F:
        while True:
            tag = (tag << 8) | data[offset]
            offset += 1
            if not data[offset - 1] & 0x80:
                break
    first = data[offset]
    offset += 1
    if first < 0x80:
        length = first
    else:
        count = first & 0x7F
        if count == 0 or count > 4:
            raise ValueError(f"unsupported BER length form 0x{first:02x} at {start}")
        length = int.from_bytes(data[offset : offset + count])
        offset += count
    return tag, offset, length


def parse(data: bytes) -> list[Tlv]:
    """The objects that follow each other in *data*."""
    objects: list[Tlv] = []
    offset = 0
    while offset < len(data):
        tag, value_at, length = header(data, offset)
        end = value_at + length
        if end > len(data):
            raise ValueError(f"tag 0x{tag:x} claims {length} bytes, {len(data) - value_at} remain")
        objects.append(Tlv(tag, data[value_at:end], data[offset:end]))
        offset = end
    return objects


def find(data: bytes, tag: int) -> bytes | None:
    """The value of the first object with *tag* in *data*, if any."""
    return next((o.value for o in parse(data) if o.tag == tag), None)
