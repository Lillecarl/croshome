"""Chip Authentication version 1 with ECDH (ICAO 9303 part 11, section 6.2; BSI TR-03110 part 1, 3.4).

Passive Authentication proves the data is what the issuer signed, not
that this chip is the one the issuer wrote it to: signed data copies.
Chip Authentication closes that. The terminal agrees new session keys
with the chip's static key from DG14, which Passive Authentication
covers. Only a chip that holds the private key derives the same keys,
so an answer that verifies under them proves the chip genuine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from asn1crypto import keys

from plugd_emrtd import ec, tlv
from plugd_emrtd.card import Card, CardError
from plugd_emrtd.pace import kdf, random_key
from plugd_emrtd.passive import curve_of
from plugd_emrtd.sm import AES, DES3, SecureMessaging

if TYPE_CHECKING:
    from collections.abc import Callable

#: id-CA-ECDH: 0.4.0.127.0.7.2.2.3.2, as DER content octets. One more arc names the cipher.
ID_CA_ECDH: Final = bytes.fromhex("04007F000702020302")
#: id-PK-ECDH: 0.4.0.127.0.7.2.2.1.2, the chip's static ECDH key.
ID_PK_ECDH: Final = bytes.fromhex("04007F000702020102")
#: The last arc of an id-CA-ECDH OID: key length in bytes. 1 is 3DES, the others AES.
KEY_LENGTHS: Final = {1: 16, 2: 16, 3: 24, 4: 32}
DES3_ARC: Final = 1


@dataclass(frozen=True, slots=True)
class ChipKey:
    """One Chip Authentication protocol of DG14 and the static key it runs with."""

    oid: bytes
    key_length: int
    #: Sent only when DG14 holds more than one key.
    key_id: int | None
    curve: ec.Curve
    public: ec.Point

    @property
    def des3(self) -> bool:
        return self.oid[-1] == DES3_ARC


def _integer(field: tlv.Tlv | None) -> int | None:
    return int.from_bytes(field.value) if field is not None and field.tag == 0x02 else None


def parse_dg14(dg14: bytes) -> ChipKey:
    """The first ECDH Chip Authentication in DG14 that this code runs; raises ValueError when there is none."""
    outer = tlv.find(dg14, 0x6E)
    infos = tlv.find(outer if outer is not None else b"", 0x31)
    if infos is None:
        raise ValueError("DG14 holds no SecurityInfos")
    protocols: list[tuple[bytes, int | None]] = []
    public_keys: dict[int | None, bytes] = {}
    for info in tlv.parse(infos):
        if info.tag != 0x30:
            continue
        fields = tlv.parse(info.value)
        if not fields or fields[0].tag != 0x06:
            continue
        oid = fields[0].value
        if len(oid) == len(ID_CA_ECDH) + 1 and oid.startswith(ID_CA_ECDH) and oid[-1] in KEY_LENGTHS:
            protocols.append((oid, _integer(fields[2]) if len(fields) > 2 else None))
        elif oid == ID_PK_ECDH and len(fields) > 1:
            public_keys[_integer(fields[2]) if len(fields) > 2 else None] = fields[1].raw
    for oid, key_id in protocols:
        spki = public_keys.get(key_id)
        if spki is None and len(public_keys) == 1:
            [(key_id, spki)] = public_keys.items()
        if spki is None:
            continue
        info = keys.PublicKeyInfo.load(spki)
        curve = curve_of(info["algorithm"]["parameters"])
        public = curve.decode(info["public_key"].native)
        return ChipKey(oid, KEY_LENGTHS[oid[-1]], key_id if len(public_keys) > 1 else None, curve, public)
    raise ValueError("DG14 offers no ECDH Chip Authentication with its key")


async def run_ca(card: Card, key: ChipKey, *, keygen: Callable[[ec.Curve], int] = random_key) -> SecureMessaging:
    """Agree new session keys with the chip's static key; the caller sets them on *card*.

    Both commands go under the current secure messaging. Nothing here
    proves the chip yet: the first answer under the new keys does.
    """
    curve = key.curve
    secret_key = keygen(curve)
    ephemeral = curve.multiply(secret_key, curve.generator)
    if ephemeral is None:
        raise CardError("terminal key is zero")
    point = curve.encode(ephemeral)
    reference = tlv.encode(0x84, bytes([key.key_id])) if key.key_id is not None else b""
    if key.des3:
        await card.transmit("MSE:Set KAT", b"\x00\x22\x41\xa6", tlv.encode(0x91, point) + reference)
    else:
        await card.transmit("MSE:Set AT", b"\x00\x22\x41\xa4", tlv.encode(0x80, key.oid) + reference)
        await card.transmit(
            "chip authentication", b"\x00\x86\x00\x00", tlv.encode(0x7C, tlv.encode(0x80, point)), le=256
        )
    shared = curve.multiply(secret_key, key.public)
    if shared is None:
        raise CardError("key agreement gave the point at infinity")
    secret = shared.x.to_bytes(curve.size)
    k_enc, k_mac = kdf(secret, 1, key.key_length), kdf(secret, 2, key.key_length)
    return SecureMessaging(k_enc, k_mac, suite=DES3 if key.des3 else AES)
