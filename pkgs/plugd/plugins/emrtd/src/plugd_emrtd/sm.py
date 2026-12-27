"""Secure messaging (ICAO 9303 part 11, section 9.8): AES after PACE (BSI TR-03110 part 3, F.2), 3DES after BAC."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.cmac import CMAC

from plugd_emrtd import tlv

if TYPE_CHECKING:
    from collections.abc import Callable

BLOCK: Final = 16
MAC_LENGTH: Final = 8
TAG_DATA: Final = 0x87
TAG_LE: Final = 0x97
TAG_STATUS: Final = 0x99
TAG_MAC: Final = 0x8E


class SecureMessagingError(Exception):
    pass


def pad(data: bytes, block: int = BLOCK) -> bytes:
    """ISO/IEC 9797-1 padding method 2."""
    data += b"\x80"
    return data + b"\x00" * (-len(data) % block)


def unpad(data: bytes) -> bytes:
    end = data.rstrip(b"\x00")
    if not end.endswith(b"\x80"):
        raise SecureMessagingError("encrypted data has no 0x80 padding")
    return end[:-1]


def cmac(key: bytes, data: bytes) -> bytes:
    mac = CMAC(algorithms.AES(key))
    mac.update(data)
    return mac.finalize()[:MAC_LENGTH]


def _ecb(key: bytes, block: bytes) -> bytes:
    # One block only: the IV is the encrypted counter (TR-03110 part 3, F.2.2).
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(block) + encryptor.finalize()


def _cbc(key: bytes, iv: bytes, data: bytes, *, decrypt: bool) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    context = cipher.decryptor() if decrypt else cipher.encryptor()
    return context.update(data) + context.finalize()


def cbc3(key: bytes, iv: bytes, data: bytes, *, decrypt: bool) -> bytes:
    """3DES CBC; an 8-byte key is single DES and a 16-byte key two-key 3DES, written out as the 24 bytes
    cryptography will keep accepting."""
    full = {8: key * 3, 16: key + key[:8]}.get(len(key), key)
    cipher = Cipher(TripleDES(full), modes.CBC(iv))
    context = cipher.decryptor() if decrypt else cipher.encryptor()
    return context.update(data) + context.finalize()


def retail_mac(key: bytes, data: bytes) -> bytes:
    """ISO/IEC 9797-1 MAC algorithm 3 over padded *data*: single-DES CBC, then 3DES on the last block."""
    ka, kb = key[:8], key[8:16]
    last = cbc3(ka, bytes(8), data, decrypt=False)[-8:]
    return cbc3(ka, bytes(8), cbc3(kb, bytes(8), last, decrypt=True), decrypt=False)


@dataclass(frozen=True, slots=True)
class Suite:
    """The block cipher and MAC one secure messaging session uses."""

    block: int
    #: The IV for one message, from the encryption key and the counter.
    iv: Callable[[bytes, bytes], bytes]
    cipher: Callable[..., bytes]
    mac: Callable[[bytes, bytes], bytes]


AES: Final = Suite(BLOCK, _ecb, _cbc, cmac)
#: BAC's suite: two-key 3DES with a zero IV (ICAO 9303 part 11, 9.8.6.1).
DES3: Final = Suite(8, lambda _key, _counter: bytes(8), cbc3, retail_mac)


@dataclass(slots=True)
class SecureMessaging:
    """Session keys and the send sequence counter, which both sides step for every command and answer."""

    k_enc: bytes
    k_mac: bytes
    ssc: int = 0
    suite: Suite = field(default=AES)

    def _counter(self) -> bytes:
        return self.ssc.to_bytes(self.suite.block)

    def _pad(self, data: bytes) -> bytes:
        return pad(data, self.suite.block)

    def wrap(self, header: bytes, data: bytes, le: int | None) -> bytes:
        """Protect one short command; *header* is CLA INS P1 P2 of the plain command."""
        self.ssc += 1
        masked = bytes([header[0] | 0x0C]) + header[1:4]
        body = b""
        suite = self.suite
        if data:
            iv = suite.iv(self.k_enc, self._counter())
            body += tlv.encode(TAG_DATA, b"\x01" + suite.cipher(self.k_enc, iv, self._pad(data), decrypt=False))
        if le is not None:
            body += tlv.encode(TAG_LE, bytes([le & 0xFF]))
        body += tlv.encode(TAG_MAC, suite.mac(self.k_mac, self._pad(self._counter() + self._pad(masked) + body)))
        return masked + bytes([len(body)]) + body + b"\x00"

    def unwrap(self, answer: bytes) -> bytes:
        """Check and decrypt one answer; return its data followed by the status word."""
        self.ssc += 1
        objects = {o.tag: o for o in tlv.parse(answer[:-2])}
        mac = objects.get(TAG_MAC)
        status = objects.get(TAG_STATUS)
        if mac is None or status is None:
            raise SecureMessagingError(f"answer without secure messaging objects, status {answer[-2:].hex()}")
        covered = b"".join(o.raw for t, o in objects.items() if t in {TAG_DATA, TAG_STATUS})
        if self.suite.mac(self.k_mac, self._pad(self._counter() + covered)) != mac.value:
            raise SecureMessagingError("answer MAC does not match")
        data = b""
        if (encrypted := objects.get(TAG_DATA)) is not None:
            if encrypted.value[:1] != b"\x01":
                raise SecureMessagingError("encrypted data lacks the 0x01 padding indicator")
            iv = self.suite.iv(self.k_enc, self._counter())
            data = unpad(self.suite.cipher(self.k_enc, iv, encrypted.value[1:], decrypt=True))
        return data + status.value
