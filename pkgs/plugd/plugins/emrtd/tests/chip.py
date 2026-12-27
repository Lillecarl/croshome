"""A simulated eMRTD chip: PACE-GM or BAC on the card's side, secure messaging, Chip Authentication.

It runs the configuration of our Swedish card (brainpoolP384r1, AES-256).
The protocol code it answers is pinned to ICAO's vectors in test_pace.py;
this simulator exists to drive the flow around it: candidate retries,
file reads, missing files.
"""

from __future__ import annotations

import secrets
from typing import Final

from asn1crypto import keys
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from plugd_emrtd import ec, tlv
from plugd_emrtd.bac import derive, seed_of
from plugd_emrtd.ca import ID_CA_ECDH, ID_PK_ECDH, KEY_LENGTHS
from plugd_emrtd.pace import Password, kdf, map_generic, public_key_template
from plugd_emrtd.sm import AES, DES3, Suite, cbc3, cmac, pad, retail_mac, unpad

OID: Final = bytes.fromhex("04007F00070202040204")
CURVE: Final = ec.BRAINPOOL_P384R1
KEY_LENGTH: Final = 32
CARD_ACCESS: Final = tlv.encode(
    0x31, tlv.encode(0x30, tlv.encode(0x06, OID) + tlv.encode(0x02, b"\x02") + tlv.encode(0x02, b"\x10"))
)
EMRTD_AID: Final = bytes.fromhex("A0000002471001")
MF: Final = 0x3F00
EF_CARD_ACCESS: Final = 0x011C
OK: Final = b"\x90\x00"
NOT_FOUND: Final = b"\x6a\x82"
SECURITY_STATUS: Final = b"\x69\x82"
AUTH_FAILED: Final = b"\x63\x00"
WRONG_DATA: Final = b"\x6a\x80"
#: The chip's static Chip Authentication key; DG14 from :func:`dg14` carries its public half.
CA_KEY: Final = 0x1D2C3B4A5968778695A4B3C2D1E0F00112233445566778899AABBCCDDEEFF00112233445566778899
CA_AES_256: Final = ID_CA_ECDH + b"\x04"
CA_3DES: Final = ID_CA_ECDH + b"\x01"


def explicit_domain(curve: ec.Curve) -> keys.SpecifiedECDomain:
    """*curve* spelled out as numbers, as ICAO certificates and DG14 carry it."""
    size = curve.size
    return keys.SpecifiedECDomain(
        {
            "version": "ecdpVer1",
            "field_id": {"field_type": "prime_field", "parameters": curve.p},
            "curve": {"a": curve.a.to_bytes(size), "b": curve.b.to_bytes(size)},
            "base": b"\x04" + curve.generator.x.to_bytes(size) + curve.generator.y.to_bytes(size),
            "order": curve.order,
            "cofactor": 1,
        }
    )


def dg14(key: int = CA_KEY, oid: bytes = CA_AES_256, curve: ec.Curve = CURVE) -> bytes:
    """A DG14 offering Chip Authentication *oid* with the public half of *key*."""
    public = curve.multiply(key, curve.generator)
    if public is None:
        raise ValueError("key is zero")
    spki = keys.PublicKeyInfo(
        {
            "algorithm": {
                "algorithm": "ec",
                "parameters": keys.ECDomainParameters("specified", explicit_domain(curve)),
            },
            "public_key": curve.encode(public),
        }
    ).dump()
    public_key_info = tlv.encode(0x30, tlv.encode(0x06, ID_PK_ECDH) + spki)
    ca_info = tlv.encode(0x30, tlv.encode(0x06, oid) + tlv.encode(0x02, b"\x01"))
    return tlv.encode(0x6E, tlv.encode(0x31, public_key_info + ca_info))


def _cbc(key: bytes, iv: bytes, data: bytes, *, decrypt: bool) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    context = cipher.decryptor() if decrypt else cipher.encryptor()
    return context.update(data) + context.finalize()


def _ecb(key: bytes, block: bytes) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(block) + encryptor.finalize()


class Chip:
    def __init__(
        self, password: str | Password, files: dict[int, bytes], *, pace: bool = True, ca_key: int = CA_KEY
    ) -> None:
        """A chip opened by *password* (a CAN, or the MRZ); without *pace*, an older one that answers only BAC.

        *ca_key* is the private key Chip Authentication runs with; a clone has another than DG14 says.
        """
        self.password = Password.can(password) if isinstance(password, str) else password
        self.pace = pace
        self.ca_key = ca_key
        self.chip_authenticated = False
        self.files = files
        self.attempts = 0
        self._reset()
        self._selected: int | None = None
        self._in_app = False

    def power_up(self) -> None:
        """A new session, as when the card comes back into the reader's field."""
        self._reset()
        self._selected = None
        self._in_app = False

    def _reset(self) -> None:
        self._nonce = b""
        self._generator: ec.Point | None = None
        self._public: ec.Point | None = None
        self._secret_key = 0
        self._k_enc = b""
        self._k_mac = b""
        self._ssc: int | None = None
        self._suite = AES
        self._rnd_ic = b""
        self._ca_oid = b""
        #: Session keys from Chip Authentication, used from the command after the one that made them.
        self._next: tuple[bytes, bytes, Suite] | None = None

    async def __call__(self, apdu: bytes) -> bytes:
        if self._ssc is None:
            return self._plain(apdu)
        return self._protected(apdu)

    # -- in the clear

    def _plain(self, apdu: bytes) -> bytes:
        ins, data = apdu[1], apdu[5 : 5 + apdu[4]] if len(apdu) > 5 else b""
        if ins == 0xA4:
            return self._select(apdu[2], data, protected=False)
        if ins == 0xB0:
            if self._selected != EF_CARD_ACCESS:
                return SECURITY_STATUS
            offset = int.from_bytes(apdu[2:4])
            return CARD_ACCESS[offset : offset + (apdu[4] or 256)] + OK
        if ins == 0x22:
            self._reset()
            return OK
        if ins == 0x86 and self.pace:
            return self._authenticate(tlv.find(data, 0x7C) or b"")
        if ins == 0x84 and not self.pace:
            self._rnd_ic = secrets.token_bytes(8)
            return self._rnd_ic + OK
        if ins == 0x82 and not self.pace and self._rnd_ic:
            return self._bac(data)
        return b"\x6d\x00"

    def _bac(self, data: bytes) -> bytes:
        seed = seed_of(self.password)
        k_enc, k_mac = derive(seed, 1), derive(seed, 2)
        e_ifd, m_ifd = data[:32], data[32:40]
        self.attempts += 1
        if retail_mac(k_mac, pad(e_ifd, 8)) != m_ifd:
            return AUTH_FAILED
        plain = cbc3(k_enc, bytes(8), e_ifd, decrypt=True)
        rnd_ifd, rnd_ic, k_ifd = plain[:8], plain[8:16], plain[16:32]
        if rnd_ic != self._rnd_ic:
            return AUTH_FAILED
        k_ic = secrets.token_bytes(16)
        e_ic = cbc3(k_enc, bytes(8), rnd_ic + rnd_ifd + k_ic, decrypt=False)
        session = bytes(a ^ b for a, b in zip(k_ifd, k_ic, strict=True))
        self._k_enc, self._k_mac, self._suite = derive(session, 1), derive(session, 2), DES3
        self._ssc = int.from_bytes(rnd_ic[4:] + rnd_ifd[4:])
        return e_ic + retail_mac(k_mac, pad(e_ic, 8)) + OK

    def _select(self, p1: int, data: bytes, *, protected: bool) -> bytes:
        if p1 == 0x04:
            self._in_app = data == EMRTD_AID
            self._selected = None
            return OK if self._in_app else NOT_FOUND
        fid = int.from_bytes(data)
        if p1 == 0x00 and fid == MF:
            self._in_app = False
            self._selected = MF
            return OK
        if fid == EF_CARD_ACCESS and not self._in_app and self.pace:
            self._selected = fid
            return OK
        if fid == EF_CARD_ACCESS:
            return NOT_FOUND
        if not protected:
            return SECURITY_STATUS
        if fid not in self.files:
            return NOT_FOUND
        self._selected = fid
        return OK

    def _authenticate(self, inner: bytes) -> bytes:
        objects = {o.tag: o.value for o in tlv.parse(inner)}
        if not objects:
            self._nonce = secrets.token_bytes(16)
            k_pi = kdf(self.password.secret, 3, KEY_LENGTH)
            return tlv.encode(0x7C, tlv.encode(0x80, _cbc(k_pi, b"\x00" * 16, self._nonce, decrypt=False))) + OK
        if 0x81 in objects:
            key = secrets.randbelow(CURVE.order - 1) + 1
            terminal = CURVE.decode(objects[0x81])
            shared = CURVE.multiply(key, terminal)
            if shared is None:
                return b"\x6a\x80"
            self._generator = map_generic(CURVE, self._nonce, shared)
            public = CURVE.multiply(key, CURVE.generator)
            if public is None:
                return b"\x6a\x80"
            return tlv.encode(0x7C, tlv.encode(0x82, CURVE.encode(public))) + OK
        if 0x83 in objects and self._generator is not None:
            self._terminal = CURVE.decode(objects[0x83])
            self._secret_key = secrets.randbelow(CURVE.order - 1) + 1
            self._public = CURVE.multiply(self._secret_key, self._generator)
            point = CURVE.multiply(self._secret_key, self._terminal)
            if self._public is None or point is None:
                return b"\x6a\x80"
            secret = point.x.to_bytes(CURVE.size)
            self._k_enc, self._k_mac = kdf(secret, 1, KEY_LENGTH), kdf(secret, 2, KEY_LENGTH)
            return tlv.encode(0x7C, tlv.encode(0x84, CURVE.encode(self._public))) + OK
        if 0x85 in objects and self._public is not None:
            self.attempts += 1
            expected = cmac(self._k_mac, public_key_template(OID, CURVE.encode(self._public)))
            if objects[0x85] != expected:
                self._reset()
                return AUTH_FAILED
            token = cmac(self._k_mac, public_key_template(OID, CURVE.encode(self._terminal)))
            self._ssc = 0
            return tlv.encode(0x7C, tlv.encode(0x86, token)) + OK
        return b"\x6a\x80"

    # -- under secure messaging

    def _counter(self) -> bytes:
        if self._ssc is None:
            raise AssertionError("no secure messaging session")
        return self._ssc.to_bytes(self._suite.block)

    def _protected(self, apdu: bytes) -> bytes:
        if self._ssc is None:
            raise AssertionError("no secure messaging session")
        self._ssc += 1
        header, body = apdu[:4], apdu[5 : 5 + apdu[4]]
        objects = tlv.parse(body)
        found = {o.tag: o for o in objects}
        covered = b"".join(o.raw for o in objects if o.tag in {0x87, 0x97})
        suite, block = self._suite, self._suite.block
        if suite.mac(self._k_mac, pad(self._counter() + pad(header, block) + covered, block)) != found[0x8E].value:
            self._reset()
            return b"\x69\x88"
        data = b""
        if 0x87 in found:
            iv = suite.iv(self._k_enc, self._counter())
            data = unpad(suite.cipher(self._k_enc, iv, found[0x87].value[1:], decrypt=True))
        le = found[0x97].value[0] if 0x97 in found else None
        answer = self._command(header[1], header[2:4], data, le)
        response = self._respond(answer[:-2], answer[-2:])
        if self._next is not None:
            self._k_enc, self._k_mac, self._suite = self._next
            self._ssc, self._next = 0, None
            self.chip_authenticated = True
        return response

    def _agree(self, oid: bytes, encoded: bytes) -> bytes:
        try:
            terminal = CURVE.decode(encoded)
        except ValueError:
            return WRONG_DATA
        shared = CURVE.multiply(self.ca_key, terminal)
        if shared is None:
            return WRONG_DATA
        secret, length = shared.x.to_bytes(CURVE.size), KEY_LENGTHS[oid[-1]]
        self._next = (kdf(secret, 1, length), kdf(secret, 2, length), DES3 if oid == CA_3DES else AES)
        return OK

    def _command(self, ins: int, p: bytes, data: bytes, le: int | None) -> bytes:
        if ins == 0xA4:
            return self._select(p[0], data, protected=True)
        if ins == 0x22 and p == b"\x41\xa4":
            self._ca_oid = tlv.find(data, 0x80) or b""
            return OK if self._ca_oid == CA_AES_256 else WRONG_DATA
        if ins == 0x22 and p == b"\x41\xa6":
            return self._agree(CA_3DES, tlv.find(data, 0x91) or b"")
        if ins == 0x86 and self._ca_oid:
            point = tlv.find(tlv.find(data, 0x7C) or b"", 0x80)
            status = self._agree(self._ca_oid, point or b"")
            return tlv.encode(0x7C, b"") + status if status == OK else status
        if ins == 0xB0 and self._selected in self.files:
            offset = int.from_bytes(p)
            return self.files[self._selected][offset : offset + (le or 256)] + OK
        return SECURITY_STATUS

    def _respond(self, data: bytes, status: bytes) -> bytes:
        if self._ssc is None:
            raise AssertionError("no secure messaging session")
        self._ssc += 1
        body = b""
        suite, block = self._suite, self._suite.block
        if data:
            iv = suite.iv(self._k_enc, self._counter())
            body += tlv.encode(0x87, b"\x01" + suite.cipher(self._k_enc, iv, pad(data, block), decrypt=False))
        body += tlv.encode(0x99, status)
        return body + tlv.encode(0x8E, suite.mac(self._k_mac, pad(self._counter() + body, block))) + OK
