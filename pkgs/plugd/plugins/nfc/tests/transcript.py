"""The ST21NFCD reading an ID card on fp4 (nci_probe.py, 2026-12-27), and a fake that replays it."""

from __future__ import annotations

import os
import socket
from typing import Final

import anyio

# Each command and what the controller sent before the next command.
BASELINE: Final[list[tuple[str, list[str]]]] = [
    ("20000101", ["40000100", "60001f020120021a04040120928002030159c00d9359c0897f000000010000737d01"]),
    ("2001020000", ["6f020c1120000707020d9300004899", "400118001a7e0600020002ffff000c010501000200030000009000"]),
    (
        "2f02020201",
        ["600603010101", "4f020100", "60001fa00120021a04040120928002030159c00d9359c0897f000000010000737d01"],
    ),
    ("2001020000", ["400118001a7e0600020002ffff000c010501000200030000009000"]),
    ("21000401040102", ["600603010101", "41000100"]),
    (
        "210303010001",
        [
            "41030100",
            "6f02121120000707020d9300004c42160400005185",
            "61052901020400ff000a040004086176600120000000001413787795028031d865b085050011127520829000",
        ],
    ),
    ("00000c00a4040c07a0000002471001", ["600603010001", "600603010001", "0000029000"]),
    ("21060100", ["6f02121120001a0d038aab00000302900000008205", "41060100"]),
]
CARD_UID: Final = bytes.fromhex("08617660")
SELECT_EMRTD: Final = bytes.fromhex("00a4040c07a0000002471001")
ACTIVATED: Final = BASELINE[5][1][2]
# A card whose SEL_RES (0x60) offers ISO-DEP and NFC-DEP, as the ST21NFCD
# announced one on fp4 (2026-12-28; UID made up): the host must pick one.
TWO_PROTOCOLS: Final = [
    "41030100",
    "610312010400" + "0d4400070411223344556601600002",
    "610312010500" + "0d4400070411223344556601600000",
]
SELECT_ISO_DEP: Final = "210403010402"


class FakeController:
    """Answers each command with what the real controller sent, in order.

    A command out of order is recorded in :attr:`unexpected`. With
    *card_present* false, polling activates nothing. With *two_protocols*,
    the card waits for the host to select ISO-DEP.
    """

    def __init__(self, *, card_present: bool = True, two_protocols: bool = False) -> None:
        self.host, self._device = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.host.setblocking(False)
        self._device.setblocking(False)
        self._script = {cmd: rx for cmd, rx in BASELINE}
        if two_protocols:
            self._script["210303010001"] = TWO_PROTOCOLS
            self._script[SELECT_ISO_DEP] = ["41040100", ACTIVATED]
        self._card_present = card_present
        self.received: list[str] = []
        self.unexpected: list[str] = []

    def fd(self) -> int:
        """A duplicate of the host end, for the plugin to own and close."""
        return os.dup(self.host.fileno())

    async def run(self) -> None:
        while True:
            await anyio.wait_readable(self._device)
            command = self._device.recv(258).hex()
            self.received.append(command)
            replies = self._script.get(command)
            if replies is None:
                self.unexpected.append(command)
                continue
            for reply in replies:
                if reply.startswith("6105") and not self._card_present:
                    continue
                self._device.send(bytes.fromhex(reply))

    def close(self) -> None:
        self.host.close()
        self._device.close()
