"""Basic Access Control (ICAO 9303 part 11, section 4.3): the MRZ opens chips that offer no PACE.

Older passports and ID cards answer only BAC. It gives 3DES secure
messaging, keyed from the document number and the dates of birth and
expiry printed in the MRZ.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import TYPE_CHECKING, Final

from plugd_emrtd.card import Card, CardError
from plugd_emrtd.sm import DES3, SecureMessaging, cbc3, pad, retail_mac

if TYPE_CHECKING:
    from collections.abc import Callable

    from plugd_emrtd.pace import Password

KEY_ENC: Final = 1
KEY_MAC: Final = 2
NONCE_LENGTH: Final = 8
KEY_LENGTH: Final = 16


def adjust_parity(key: bytes) -> bytes:
    """Each byte's low bit set so the byte has odd parity, as DES keys are written."""
    return bytes((b & 0xFE) | ((bin(b >> 1).count("1") + 1) % 2) for b in key)


def derive(seed: bytes, counter: int) -> bytes:
    """ICAO 9303 part 11, 9.7.1 with 3DES: the first 16 bytes of SHA-1, parity adjusted."""
    # ICAO 9303 fixes SHA-1 here; it is not a choice to revisit.
    return adjust_parity(hashlib.sha1(seed + counter.to_bytes(4)).digest()[:KEY_LENGTH])


def seed_of(password: Password) -> bytes:
    """K_seed: the first 16 bytes of the SHA-1 of the MRZ information, which Password.mrz holds whole."""
    return password.secret[:KEY_LENGTH]


async def run_bac(
    card: Card,
    password: Password,
    *,
    random: Callable[[int], bytes] = secrets.token_bytes,
) -> SecureMessaging:
    """Run BAC with an MRZ *password* and return the session's secure messaging.

    *random* draws RND.IFD, then K.IFD.
    """
    seed = seed_of(password)
    k_enc, k_mac = derive(seed, KEY_ENC), derive(seed, KEY_MAC)
    rnd_ic = await card.transmit("get challenge", b"\x00\x84\x00\x00", le=NONCE_LENGTH)
    if len(rnd_ic) != NONCE_LENGTH:
        raise CardError(f"get challenge: {len(rnd_ic)} bytes, not {NONCE_LENGTH}")
    rnd_ifd, k_ifd = random(NONCE_LENGTH), random(KEY_LENGTH)
    e_ifd = cbc3(k_enc, bytes(8), rnd_ifd + rnd_ic + k_ifd, decrypt=False)
    m_ifd = retail_mac(k_mac, pad(e_ifd, 8))
    answer = await card.transmit("external authenticate", b"\x00\x82\x00\x00", e_ifd + m_ifd, le=40)
    e_ic, m_ic = answer[:32], answer[32:40]
    if len(answer) != 40 or retail_mac(k_mac, pad(e_ic, 8)) != m_ic:
        raise CardError("external authenticate: the chip's MAC does not match")
    plain = cbc3(k_enc, bytes(8), e_ic, decrypt=True)
    if plain[:8] != rnd_ic or plain[8:16] != rnd_ifd:
        raise CardError("external authenticate: the chip's nonces do not match")
    k_ic = plain[16:32]
    session_seed = bytes(a ^ b for a, b in zip(k_ifd, k_ic, strict=True))
    ssc = int.from_bytes(rnd_ic[4:] + rnd_ifd[4:])
    return SecureMessaging(derive(session_seed, KEY_ENC), derive(session_seed, KEY_MAC), ssc, DES3)
