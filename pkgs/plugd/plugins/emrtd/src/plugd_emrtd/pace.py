"""PACE with ECDH generic mapping (ICAO 9303 part 11, section 4.4; BSI TR-03110 part 2).

The chip proves it knows the password (the CAN printed on the card, or
the MRZ) without either side sending it, and both sides end with session
keys for secure messaging. Chip-authenticated mapping (CAM) runs the
same exchange; the extra data the chip sends then is kept for a later
check and not verified here.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from plugd_emrtd import ec, tlv
from plugd_emrtd.card import Card, CardError
from plugd_emrtd.sm import SecureMessaging, cmac

if TYPE_CHECKING:
    from collections.abc import Callable

#: id-PACE: 0.4.0.127.0.7.2.2.4, as the DER content octets of the OID.
ID_PACE: Final = bytes.fromhex("04007F0007020204")
#: The last OID arc: the cipher and its key length in bytes.
KEY_LENGTHS: Final = {2: 16, 3: 24, 4: 32}
PASSWORD_MRZ: Final = 1
PASSWORD_CAN: Final = 2
CAN_LENGTH: Final = 6


class Mapping(StrEnum):
    GM = "generic mapping"
    CAM = "chip-authenticated mapping"


#: The OID arc after id-PACE that names ECDH with each mapping.
MAPPING_ARCS: Final = {2: Mapping.GM, 6: Mapping.CAM}


@dataclass(frozen=True, slots=True)
class PaceInfo:
    """One PACEInfo from EF.CardAccess that this code can run."""

    oid: bytes
    mapping: Mapping
    key_length: int
    parameter_id: int
    curve: ec.Curve


def parse_card_access(data: bytes) -> list[PaceInfo]:
    """The PACE protocols in EF.CardAccess that use ECDH, GM or CAM, AES and a known curve, in card order."""
    infos: list[PaceInfo] = []
    [security_infos] = tlv.parse(data)
    for info in tlv.parse(security_infos.value):
        fields = tlv.parse(info.value)
        oid = fields[0].value
        if len(oid) != len(ID_PACE) + 2 or not oid.startswith(ID_PACE) or len(fields) < 3:
            continue
        mapping = MAPPING_ARCS.get(oid[-2])
        key_length = KEY_LENGTHS.get(oid[-1])
        parameter_id = int.from_bytes(fields[2].value)
        curve = ec.STANDARDISED.get(parameter_id)
        if mapping is None or key_length is None or curve is None:
            continue
        infos.append(PaceInfo(oid, mapping, key_length, parameter_id, curve))
    return infos


def _check_digit(field: str) -> str:
    weights = (7, 3, 1)
    total = 0
    for index, char in enumerate(field):
        if char.isdigit():
            value = int(char)
        elif char.isalpha():
            value = ord(char.upper()) - ord("A") + 10
        else:
            value = 0
        total += value * weights[index % 3]
    return str(total % 10)


@dataclass(frozen=True, slots=True)
class Password:
    secret: bytes
    reference: int

    @classmethod
    def can(cls, digits: str) -> Password:
        if len(digits) != CAN_LENGTH or not digits.isdigit():
            raise ValueError(f"a CAN is {CAN_LENGTH} digits")
        return cls(digits.encode(), PASSWORD_CAN)

    @classmethod
    def mrz(cls, document: str, birth: str, expiry: str) -> Password:
        """From the MRZ's document number and the YYMMDD dates of birth and expiry."""
        document = document.upper().ljust(9, "<")
        info = "".join(f + _check_digit(f) for f in (document, birth, expiry))
        # ICAO 9303 fixes SHA-1 here; it is not a choice to revisit.
        return cls(hashlib.sha1(info.encode()).digest(), PASSWORD_MRZ)


def kdf(secret: bytes, counter: int, key_length: int) -> bytes:
    """ICAO 9303 part 11, 9.7.1: SHA-1 for 128-bit keys, SHA-256 for longer ones."""
    data = secret + counter.to_bytes(4)
    if key_length == 16:
        return hashlib.sha1(data).digest()[:16]
    return hashlib.sha256(data).digest()[:key_length]


def map_generic(curve: ec.Curve, nonce: bytes, shared: ec.Point) -> ec.Point:
    """The session's generator: ``s * G + H``."""
    mapped = curve.add(curve.multiply(int.from_bytes(nonce), curve.generator), shared)
    if mapped is None:
        raise CardError("generic mapping gave the point at infinity")
    return mapped


def public_key_template(oid: bytes, point: bytes) -> bytes:
    """The public key data object the authentication tokens are MACs of."""
    return tlv.encode(0x7F49, tlv.encode(0x06, oid) + tlv.encode(0x86, point))


def random_key(curve: ec.Curve) -> int:
    return secrets.randbelow(curve.order - 1) + 1


async def _authenticate(card: Card, step: str, tag: int, value: bytes, *, last: bool = False) -> bytes:
    """One GENERAL AUTHENTICATE; all but the last are chained (CLA 10)."""
    header = (b"\x00" if last else b"\x10") + b"\x86\x00\x00"
    data = tlv.encode(0x7C, tlv.encode(tag, value) if tag else b"")
    answer = await card.transmit(step, header, data, le=256)
    inner = tlv.find(answer, 0x7C)
    if inner is None:
        raise CardError(f"{step}: no dynamic authentication data in the answer")
    return inner


def _field(inner: bytes, tag: int, step: str) -> bytes:
    value = tlv.find(inner, tag)
    if value is None:
        raise CardError(f"{step}: the answer lacks tag 0x{tag:02x}")
    return value


async def run_pace(
    card: Card,
    info: PaceInfo,
    password: Password,
    *,
    keygen: Callable[[ec.Curve], int] = random_key,
) -> SecureMessaging:
    """Run PACE and return the session's secure messaging; *keygen* draws the terminal's ephemeral keys."""
    curve = info.curve
    await card.transmit(
        "MSE:Set AT",
        b"\x00\x22\xc1\xa4",
        tlv.encode(0x80, info.oid)
        + tlv.encode(0x83, bytes([password.reference]))
        + tlv.encode(0x84, bytes([info.parameter_id])),
    )

    encrypted = _field(await _authenticate(card, "get nonce", 0, b""), 0x80, "get nonce")
    k_pi = kdf(password.secret, 3, info.key_length)
    decryptor = Cipher(algorithms.AES(k_pi), modes.CBC(b"\x00" * 16)).decryptor()
    nonce = decryptor.update(encrypted) + decryptor.finalize()

    mapping_key = keygen(curve)
    mapping_public = curve.multiply(mapping_key, curve.generator)
    if mapping_public is None:
        raise CardError("terminal mapping key is zero")
    inner = await _authenticate(card, "map nonce", 0x81, curve.encode(mapping_public))
    chip_mapping = curve.decode(_field(inner, 0x82, "map nonce"))
    shared = curve.multiply(mapping_key, chip_mapping)
    if shared is None:
        raise CardError("mapping gave the point at infinity")
    generator = map_generic(curve, nonce, shared)

    agreement_key = keygen(curve)
    terminal_public = curve.multiply(agreement_key, generator)
    if terminal_public is None:
        raise CardError("terminal agreement key is zero")
    inner = await _authenticate(card, "key agreement", 0x83, curve.encode(terminal_public))
    chip_public = curve.decode(_field(inner, 0x84, "key agreement"))
    if chip_public == terminal_public:
        raise CardError("the chip echoed the terminal's public key")
    secret_point = curve.multiply(agreement_key, chip_public)
    if secret_point is None:
        raise CardError("key agreement gave the point at infinity")
    secret = secret_point.x.to_bytes(curve.size)
    k_enc = kdf(secret, 1, info.key_length)
    k_mac = kdf(secret, 2, info.key_length)

    token = cmac(k_mac, public_key_template(info.oid, curve.encode(chip_public)))
    inner = await _authenticate(card, "mutual authentication", 0x85, token, last=True)
    expected = cmac(k_mac, public_key_template(info.oid, curve.encode(terminal_public)))
    if _field(inner, 0x86, "mutual authentication") != expected:
        raise CardError("the chip's authentication token does not match: wrong password or a broken exchange")
    return SecureMessaging(k_enc, k_mac)
