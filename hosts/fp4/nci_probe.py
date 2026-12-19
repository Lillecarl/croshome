"""Read an ISO-DEP card through the kernel's NCI raw device, as Android's NFC
stack would: reset, init, poll NFC-A, then SELECT the eMRTD application that
passports and ID cards carry. Prints one JSON object on stdout.

The host's NFC must be down (nfctool -d nfc0 -0) and Android's NFC off, or
opening the device fails with EBUSY.
"""

from __future__ import annotations

import argparse
import json
import os
import select
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import Final

CORE_RESET: Final = bytes.fromhex("20000101")
CORE_INIT: Final = bytes.fromhex("2001020000")
ST_NFC_MODE_ON: Final = bytes.fromhex("2f02020201")
# One mapping: ISO-DEP in poll mode over the ISO-DEP RF interface.
RF_DISCOVER_MAP: Final = bytes.fromhex("21000401040102")
# One configuration: NFC-A passive poll, every period.
RF_DISCOVER: Final = bytes.fromhex("210303010001")
RF_DEACTIVATE_IDLE: Final = bytes.fromhex("21060100")
# SELECT by AID A0000002471001 (ICAO eMRTD), no response data.
SELECT_EMRTD: Final = bytes.fromhex("00a4040c07a0000002471001")


@dataclass
class Report:
    device: str
    steps: list[str] = field(default_factory=list)
    manufacturer: int | None = None
    card: str | None = None
    status_word: str | None = None
    ok: bool = False


class Controller:
    def __init__(self, fd: int, report: Report) -> None:
        self.fd = fd
        self.report = report

    def send(self, packet: bytes) -> None:
        os.write(self.fd, packet)

    def receive(self, timeout: float) -> bytes | None:
        ready, _, _ = select.select([self.fd], [], [], timeout)
        return os.read(self.fd, 258) if ready else None

    def wait_for(self, prefix: bytes, timeout: float) -> bytes:
        """Return the first packet starting with `prefix`, skipping the rest."""
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            packet = self.receive(left)
            if packet is None:
                break
            self.report.steps.append(f"rx {packet.hex()}")
            if packet.startswith(prefix):
                return packet
        raise TimeoutError(f"no packet starting {prefix.hex()} within {timeout} s")

    def command(self, packet: bytes, timeout: float = 1.0) -> bytes:
        self.report.steps.append(f"tx {packet.hex()}")
        self.send(packet)
        # A response has message type 2 and the command's GID and OID.
        response = self.wait_for(bytes([0x40 | (packet[0] & 0x0F), packet[1]]), timeout)
        if len(response) < 4 or response[3] != 0:
            raise RuntimeError(f"{packet[:2].hex()} failed: {response.hex()}")
        return response


def probe(controller: Controller, poll_seconds: float) -> None:
    report = controller.report
    controller.command(CORE_RESET)
    reset = controller.wait_for(bytes.fromhex("6000"), 1.0)
    if len(reset) >= 7:
        report.manufacturer = reset[6]
    controller.command(CORE_INIT)
    if report.manufacturer == 0x02:
        # The ST21NFCD may restart into NFC mode, and then wants CORE_INIT again.
        report.steps.append(f"tx {ST_NFC_MODE_ON.hex()}")
        controller.send(ST_NFC_MODE_ON)
        try:
            controller.wait_for(bytes.fromhex("6000"), 1.0)
            controller.command(CORE_INIT)
        except TimeoutError:
            report.steps.append("no restart after NFC mode on")
    controller.command(RF_DISCOVER_MAP)
    controller.command(RF_DISCOVER)
    activated = controller.wait_for(bytes.fromhex("6105"), poll_seconds)
    report.card = activated.hex()
    data = bytes([0x00, 0x00, len(SELECT_EMRTD)]) + SELECT_EMRTD
    report.steps.append(f"tx {data.hex()}")
    controller.send(data)
    answer = controller.wait_for(bytes.fromhex("0000"), 2.0)
    report.status_word = answer[-2:].hex()
    controller.command(RF_DEACTIVATE_IDLE)
    report.ok = True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--device", default="/dev/nci0")
    parser.add_argument("--poll-seconds", type=float, default=30.0)
    args = parser.parse_args()
    report = Report(device=args.device)
    fd = os.open(args.device, os.O_RDWR)
    try:
        probe(Controller(fd, report), args.poll_seconds)
    except (TimeoutError, RuntimeError) as error:
        report.steps.append(f"error: {error}")
    finally:
        os.close(fd)
    print(json.dumps(asdict(report)))
    sys.exit(0 if report.ok else 1)


if __name__ == "__main__":
    main()
