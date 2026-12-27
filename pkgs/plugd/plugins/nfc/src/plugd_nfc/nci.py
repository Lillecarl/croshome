"""NCI over the kernel's raw device, as Android's NFC stack speaks it.

The packet sequence is the one hosts/fp4/nci_probe.py proved on the
ST21NFCD: reset, init, NFC mode on (ST only), map ISO-DEP, poll NFC-A.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Final

import anyio

log = logging.getLogger("plugd.nfc.nci")

CORE_RESET: Final = bytes.fromhex("20000101")
CORE_INIT: Final = bytes.fromhex("2001020000")
ST_NFC_MODE_ON: Final = bytes.fromhex("2f02020201")
RF_DISCOVER_MAP_ISO_DEP: Final = bytes.fromhex("21000401040102")
RF_DISCOVER_NFC_A: Final = bytes.fromhex("210303010001")
RF_DEACTIVATE_IDLE: Final = bytes.fromhex("21060100")
RF_DEACTIVATE_DISCOVERY: Final = bytes.fromhex("21060103")
RF_DISCOVER_SELECT: Final = bytes.fromhex("2104")
PROTOCOL_ISO_DEP: Final = 0x04
INTERFACE_ISO_DEP: Final = 0x02
#: RF_DISCOVER_NTF's last byte when another candidate follows.
MORE_CANDIDATES: Final = 0x02

RESET_NTF: Final = bytes.fromhex("6000")
CREDITS_NTF: Final = bytes.fromhex("6006")
DISCOVER_NTF: Final = bytes.fromhex("6103")
INTF_ACTIVATED_NTF: Final = bytes.fromhex("6105")
DATA_CONN_0: Final = bytes.fromhex("0000")

MANUFACTURER_ST: Final = 0x02
#: nci_probe.py's waits for an answer or a restart, and for the card's
#: answer; the ST21NFCD met them in its baseline read of an ID card.
RESPONSE_WAIT: Final = 1.0
CARD_ANSWER_WAIT: Final = 2.0
MAX_PACKET: Final = 258


class NciError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Tag:
    """A card the controller activated over ISO-DEP."""

    uid: bytes
    protocol: int
    technology: int
    raw: bytes

    @classmethod
    def parse(cls, ntf: bytes) -> Tag:
        """Read RF_INTF_ACTIVATED_NTF: NFC-A tech parameters carry the NFCID1."""
        payload = ntf[3:]
        if len(payload) < 7:
            raise NciError(f"short activation: {ntf.hex()}")
        protocol, technology = payload[2], payload[3]
        params = payload[7 : 7 + payload[6]]
        # NFC-A poll: SENS_RES (2), NFCID1 length, NFCID1, SEL_RES length, SEL_RES.
        uid = params[3 : 3 + params[2]] if len(params) >= 3 else b""
        return cls(uid=uid, protocol=protocol, technology=technology, raw=ntf)


class Controller:
    """One open NCI device. Every packet that no one waits for is logged and dropped."""

    def __init__(self, fd: int) -> None:
        self._fd = fd
        self._lock = anyio.Lock()
        self.manufacturer: int | None = None

    async def _send(self, packet: bytes) -> None:
        await anyio.wait_writable(self._fd)
        os.write(self._fd, packet)

    async def _receive(self) -> bytes:
        await anyio.wait_readable(self._fd)
        return os.read(self._fd, MAX_PACKET)

    async def _wait_for(self, prefix: bytes | tuple[bytes, ...]) -> bytes:
        while True:
            packet = await self._receive()
            if packet.startswith(prefix):
                return packet
            log.debug("nci: skipped %s", packet.hex())

    async def _command(self, packet: bytes) -> bytes:
        await self._send(packet)
        # A response has message type 2 and the command's GID and OID.
        with anyio.fail_after(RESPONSE_WAIT):
            response = await self._wait_for(bytes([0x40 | (packet[0] & 0x0F), packet[1]]))
        if len(response) < 4 or response[3] != 0:
            raise NciError(f"{packet[:2].hex()} failed: {response.hex()}")
        return response

    async def start(self) -> None:
        """Reset and initialise the controller, ready to poll."""
        async with self._lock:
            await self._command(CORE_RESET)
            with anyio.fail_after(RESPONSE_WAIT):
                reset = await self._wait_for(RESET_NTF)
            self.manufacturer = reset[6] if len(reset) >= 7 else None
            await self._command(CORE_INIT)
            if self.manufacturer == MANUFACTURER_ST:
                # The ST21NFCD restarts into NFC mode and wants CORE_INIT again.
                await self._send(ST_NFC_MODE_ON)
                try:
                    with anyio.fail_after(RESPONSE_WAIT):
                        await self._wait_for(RESET_NTF)
                except TimeoutError:
                    log.info("nci: no restart after NFC mode on")
                else:
                    await self._command(CORE_INIT)
            await self._command(RF_DISCOVER_MAP_ISO_DEP)

    async def poll(self) -> Tag:
        """Poll NFC-A until a card activates over ISO-DEP; the caller bounds the wait.

        A card that offers more than one protocol, such as ISO-DEP and NFC-DEP,
        waits for the host to pick: ISO-DEP is picked, and a card without it is
        let go so discovery goes on. A cancelled poll still stops discovery, so
        the next command finds the controller idle.
        """
        async with self._lock:
            await self._command(RF_DISCOVER_NFC_A)
            try:
                candidates: list[bytes] = []
                while True:
                    packet = await self._wait_for((INTF_ACTIVATED_NTF, DISCOVER_NTF))
                    if packet.startswith(INTF_ACTIVATED_NTF):
                        return Tag.parse(packet)
                    candidates.append(packet)
                    if packet[-1] == MORE_CANDIDATES:
                        continue
                    iso_dep = next((c for c in candidates if len(c) > 4 and c[4] == PROTOCOL_ISO_DEP), None)
                    candidates = []
                    if iso_dep is None:
                        await self._command(RF_DEACTIVATE_DISCOVERY)
                        continue
                    select = bytes([iso_dep[3], PROTOCOL_ISO_DEP, INTERFACE_ISO_DEP])
                    await self._command(RF_DISCOVER_SELECT + bytes([len(select)]) + select)
            except anyio.get_cancelled_exc_class():
                with anyio.CancelScope(shield=True):
                    await self._command(RF_DEACTIVATE_IDLE)
                raise

    async def transceive(self, apdu: bytes) -> bytes:
        """Send one APDU to the active card; return its answer, status word included."""
        if len(apdu) > 0xFF:
            raise NciError("APDU longer than one data packet")
        async with self._lock:
            await self._send(bytes([0x00, 0x00, len(apdu)]) + apdu)
            with anyio.fail_after(CARD_ANSWER_WAIT):
                answer = await self._wait_for(DATA_CONN_0)
            return answer[3:]

    async def idle(self) -> None:
        async with self._lock:
            await self._command(RF_DEACTIVATE_IDLE)
