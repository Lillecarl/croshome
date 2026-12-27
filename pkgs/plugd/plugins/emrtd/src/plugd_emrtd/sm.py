"""Secure messaging with AES (ICAO 9303 part 11, section 9.8; BSI TR-03110 part 3, F.2)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.cmac import CMAC

from plugd_emrtd import tlv

BLOCK: Final = 16
MAC_LENGTH: Final = 8
TAG_DATA: Final = 0x87
TAG_LE: Final = 0x97
TAG_STATUS: Final = 0x99
TAG_MAC: Final = 0x8E


class SecureMessagingError(Exception):
    pass


def pad(data: bytes) -> bytes:
    """ISO/IEC 9797-1 padding method 2."""
    data += b"\x80"
    return data + b"\x00" * (-len(data) % BLOCK)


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


@dataclass(slots=True)
class SecureMessaging:
    """Session keys and the send sequence counter, which both sides step for every command and answer."""

    k_enc: bytes
    k_mac: bytes
    ssc: int = 0

    def _counter(self) -> bytes:
        return self.ssc.to_bytes(BLOCK)

    def wrap(self, header: bytes, data: bytes, le: int | None) -> bytes:
        """Protect one short command; *header* is CLA INS P1 P2 of the plain command."""
        self.ssc += 1
        masked = bytes([header[0] | 0x0C]) + header[1:4]
        body = b""
        if data:
            iv = _ecb(self.k_enc, self._counter())
            body += tlv.encode(TAG_DATA, b"\x01" + _cbc(self.k_enc, iv, pad(data), decrypt=False))
        if le is not None:
            body += tlv.encode(TAG_LE, bytes([le & 0xFF]))
        body += tlv.encode(TAG_MAC, cmac(self.k_mac, pad(self._counter() + pad(masked) + body)))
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
        if cmac(self.k_mac, pad(self._counter() + covered)) != mac.value:
            raise SecureMessagingError("answer MAC does not match")
        data = b""
        if (encrypted := objects.get(TAG_DATA)) is not None:
            if encrypted.value[:1] != b"\x01":
                raise SecureMessagingError("encrypted data lacks the 0x01 padding indicator")
            iv = _ecb(self.k_enc, self._counter())
            data = unpad(_cbc(self.k_enc, iv, encrypted.value[1:], decrypt=True))
        return data + status.value
