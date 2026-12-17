"""Turn the FP4 into a USB touchpad for the computer at the other end of the cable.

Runs as root. It adds a HID function to the USB gadget beside adb, takes the
touchscreen and the volume keys away from the compositor (EVIOCGRAB) and sends
each touch frame as a HID report. It ends on stdin EOF, SIGTERM or SIGINT and
puts the gadget back as it was.

Modes:
  ptp    a Windows Precision Touchpad; Linux binds hid-multitouch.
  apple  a Magic Trackpad 2 (Apple's USB ids and report format); Linux binds
         hid-magicmouse.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import enum
import fcntl
import json
import os
import pathlib
import selectors
import signal
import struct
import sys
import time
from typing import Final

GADGET: Final = pathlib.Path("/sys/kernel/config/usb_gadget/g1")
FUNCTION: Final = "hid.touchpad"
SAVED: Final = pathlib.Path("/run/fp4-touchpad.json")

# The panel is 1080x2340 at 410 ppi.
PANEL_MM: Final = (66.9, 145.0)
MAX_FINGERS: Final = 5
REPORT_LENGTH: Final = 64

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SYN_REPORT, SYN_DROPPED = 0, 3
KEY_VOLUMEDOWN, KEY_VOLUMEUP = 114, 115
ABS_MT_SLOT, ABS_MT_TOUCH_MAJOR = 0x2F, 0x30
ABS_MT_POSITION_X, ABS_MT_POSITION_Y = 0x35, 0x36
ABS_MT_TRACKING_ID, ABS_MT_PRESSURE = 0x39, 0x3A

# Read only through Pad.touch; test_touchpad checks every name is a Contact field.
TOUCH_FIELDS: Final = {
    ABS_MT_TRACKING_ID: "tracking",
    ABS_MT_POSITION_X: "x",
    ABS_MT_POSITION_Y: "y",
    ABS_MT_TOUCH_MAJOR: "major",
    ABS_MT_PRESSURE: "pressure",
}

EVENT: Final = struct.Struct("llHHi")
EVIOCGRAB: Final = 0x40044590
GADGET_HID_WRITE_GET_REPORT: Final = (1 << 30) | (72 << 16) | (ord("g") << 8) | 0x42


def eviocgabs(code: int) -> int:
    return 0x80184540 + code


class Mode(enum.StrEnum):
    PTP = "ptp"
    APPLE = "apple"


class Orientation(enum.StrEnum):
    # Top of the phone to the right: the volume keys face the user, under the pad.
    LANDSCAPE = "landscape"
    PORTRAIT = "portrait"


@dataclasses.dataclass(frozen=True, slots=True)
class Identity:
    vendor: int
    product: int
    device: int
    manufacturer: str
    name: str
    protocol: int


IDENTITIES: Final = {
    # Linux Foundation, "Multifunction Composite Gadget".
    Mode.PTP: Identity(0x1D6B, 0x0104, 0x0100, "Fairphone", "FP4 Touchpad", 0),
    # Magic Trackpad 2, Lightning. hid-magicmouse takes the USB touch report
    # only from an interface with the mouse protocol (HID_TYPE_USBMOUSE).
    Mode.APPLE: Identity(0x05AC, 0x0265, 0x0110, "Apple Inc.", "Magic Trackpad 2", 2),
}


@dataclasses.dataclass(slots=True)
class Contact:
    tracking: int = -1
    x: int = 0
    y: int = 0
    major: int = 0
    pressure: int = 0


@dataclasses.dataclass(frozen=True, slots=True)
class Surface:
    """Touchscreen ranges, turned to the pad's orientation."""

    width: int
    height: int
    width_mm: float
    height_mm: float
    landscape: bool

    def turn(self, x: int, y: int) -> tuple[int, int]:
        """Raw point to pad point; landscape is the phone turned clockwise."""
        if self.landscape:
            return self.width - y, x
        return x, y


def surface_of(fd: int, orientation: Orientation) -> Surface:
    x = absinfo(fd, ABS_MT_POSITION_X)[2]
    y = absinfo(fd, ABS_MT_POSITION_Y)[2]
    if orientation is Orientation.LANDSCAPE:
        return Surface(y, x, PANEL_MM[1], PANEL_MM[0], True)
    return Surface(x, y, PANEL_MM[0], PANEL_MM[1], False)


def absinfo(fd: int, code: int) -> tuple[int, ...]:
    buf = bytearray(24)
    fcntl.ioctl(fd, eviocgabs(code), buf)
    return struct.unpack("6i", buf)


def u16(value: int) -> bytes:
    return struct.pack("<H", value)


def ptp_descriptor(surface: Surface) -> bytes:
    """Report 1: fingers, scan time, contact count, two buttons.

    No Pad Type feature: f_hid answers a GET_REPORT nobody preloaded with
    zeros, and zero means clickpad to hid-multitouch. Two buttons keep the pad
    a pad with real buttons. The 256-byte 0xff0000c5 blob puts the device in
    hid-core's Win8 group, which picks MT_CLS_WIN_8.
    """
    finger = bytes.fromhex(
        "0922 a102"
        "1500 2501 7501 9501 0947 8102 0942 8102 9506 8103"
        "7508 9501 250f 0951 8102"
        "0501 7510 550e 6511 3500"
    )
    finger += (
        b"\x09\x30\x26"
        + u16(surface.width)
        + b"\x46"
        + u16(round(surface.width_mm * 10))
    )
    finger += b"\x81\x02"
    finger += (
        b"\x09\x31\x26"
        + u16(surface.height)
        + b"\x46"
        + u16(round(surface.height_mm * 10))
    )
    finger += b"\x81\x02"
    finger += bytes.fromhex("4500 6500 5500 050d c0")
    return (
        bytes.fromhex("050d 0905 a101 8501")
        + finger * MAX_FINGERS
        + bytes.fromhex(
            "550c 660110 47ffff0000 27ffff0000 7510 9501 0956 8102"
            "4500 6500 5500 257f 7508 0954 8102"
            "0509 1901 2902 1500 2501 7501 9502 8102 9506 8103"
            "050d 8502 0955 250f 7504 9501 b102 b103"
            "0600ff 8503 09c5 1500 26ff00 7508 960001 b102"
            "c0"
        )
    )


def apple_descriptor() -> bytes:
    """A mouse with report 2; hid-magicmouse registers the touch report itself."""
    return bytes.fromhex(
        "0501 0902 a101 8502 0901 a100"
        "0509 1901 2901 1500 2501 9501 7501 8102 9507 8103"
        "0501 0930 0931 1581 257f 7508 9502 8106"
        "c0 c0"
    )


def ptp_report(
    contacts: list[tuple[int, int, int, Contact]], scan: int, buttons: int
) -> bytes:
    out = bytearray(b"\x01")
    for index in range(MAX_FINGERS):
        if index < len(contacts):
            slot, x, y, contact = contacts[index]
            tip = 0b11 if contact.tracking >= 0 else 0b01
            out += struct.pack("<BBHH", tip, slot, x, y)
        else:
            out += bytes(6)
    # A lifting finger counts: hid-multitouch parses only Contact Count fingers.
    out += struct.pack("<HBB", scan & 0xFFFF, min(len(contacts), MAX_FINGERS), buttons)
    return bytes(out)


# Magic Trackpad 2 surface, from hid-magicmouse: 160 x 114.9 mm.
APPLE_X: Final = (-3678, 3934)
APPLE_Y: Final = (-2478, 2587)
APPLE_MM: Final = (160.0, 114.9)


def apple_point(surface: Surface, x: int, y: int) -> tuple[int, int]:
    """Phone point to Apple units, at the phone's real size, centred on the pad."""
    per_mm_x = (APPLE_X[1] - APPLE_X[0]) / APPLE_MM[0]
    per_mm_y = (APPLE_Y[1] - APPLE_Y[0]) / APPLE_MM[1]
    mid_x = (APPLE_X[0] + APPLE_X[1]) / 2
    mid_y = (APPLE_Y[0] + APPLE_Y[1]) / 2
    ax = mid_x + (x / surface.width - 0.5) * surface.width_mm * per_mm_x
    ay = mid_y + (y / surface.height - 0.5) * surface.height_mm * per_mm_y
    return round(ax), round(ay)


def apple_report(
    surface: Surface, contacts: list[tuple[int, int, int, Contact]], buttons: int
) -> bytes:
    out = bytearray(b"\x02" + bytes([1 if buttons else 0]) + bytes(10))
    for slot, x, y, contact in contacts[:MAX_FINGERS]:
        if contact.tracking < 0:
            continue
        ax, ay = apple_point(surface, x, y)
        # hid-magicmouse negates Y and reads both as 13-bit signed fields.
        ax &= 0x1FFF
        ry = -ay & 0x1FFF
        major = min(255, max(1, contact.major * 2))
        out += bytes(
            [
                ax & 0xFF,
                (ax >> 8) & 0x1F | (ry & 0x07) << 5,
                (ry >> 3) & 0xFF,
                (ry >> 11) & 0x03 | 0x80,
                major,
                major,
                major,
                min(255, contact.pressure * 2),
                slot & 0x0F | 4 << 5,
            ]
        )
    return bytes(out)


def find_event(name: str) -> pathlib.Path:
    for node in sorted(pathlib.Path("/sys/class/input").glob("event*")):
        if (node / "device/name").read_text().strip() == name:
            return pathlib.Path("/dev/input") / node.name
    raise RuntimeError(f"no input device named {name!r}")


def write(path: pathlib.Path, value: str | bytes) -> None:
    if isinstance(value, bytes):
        path.write_bytes(value)
    else:
        path.write_text(value + "\n")


def udc() -> str:
    return next(pathlib.Path("/sys/class/udc").iterdir()).name


IDENTITY_FILES: Final = ("idVendor", "idProduct", "bcdDevice")
STRING_FILES: Final = ("manufacturer", "product")


def strings_dir() -> pathlib.Path:
    return GADGET / "strings/0x409"


def gadget_down() -> None:
    """Remove the touchpad function and restore the saved identity."""
    function = GADGET / "functions" / FUNCTION
    link = GADGET / "configs/c.1" / FUNCTION
    if not link.is_symlink() and not function.exists() and not SAVED.exists():
        return
    write(GADGET / "UDC", "")
    if link.is_symlink():
        link.unlink()
    if function.exists():
        function.rmdir()
    if SAVED.exists():
        saved: dict[str, str] = json.loads(SAVED.read_text())
        for key in IDENTITY_FILES:
            write(GADGET / key, saved[key])
        for key in STRING_FILES:
            write(strings_dir() / key, saved[key])
        SAVED.unlink()
    write(GADGET / "UDC", udc())


def gadget_up(identity: Identity, descriptor: bytes) -> None:
    gadget_down()
    saved = {key: (GADGET / key).read_text().strip() for key in IDENTITY_FILES}
    saved |= {key: (strings_dir() / key).read_text().strip() for key in STRING_FILES}
    SAVED.write_text(json.dumps(saved))
    write(GADGET / "UDC", "")
    write(GADGET / "idVendor", f"0x{identity.vendor:04x}")
    write(GADGET / "idProduct", f"0x{identity.product:04x}")
    write(GADGET / "bcdDevice", f"0x{identity.device:04x}")
    write(strings_dir() / "manufacturer", identity.manufacturer)
    write(strings_dir() / "product", identity.name)
    function = GADGET / "functions" / FUNCTION
    function.mkdir()
    write(function / "protocol", str(identity.protocol))
    write(function / "subclass", "0")
    write(function / "report_length", str(REPORT_LENGTH))
    # Without an OUT endpoint f_hid accepts SET_REPORT on ep0, which
    # hid-multitouch (input mode) and hid-magicmouse (multitouch on) send.
    write(function / "no_out_endpoint", "1")
    write(function / "report_desc", descriptor)
    (GADGET / "configs/c.1" / FUNCTION).symlink_to(function)
    write(GADGET / "UDC", udc())


def hidg_device() -> pathlib.Path:
    dev = (GADGET / "functions" / FUNCTION / "dev").read_text().strip()
    major, minor = dev.split(":")
    for node in pathlib.Path("/sys/class/hidg").iterdir():
        if (node / "dev").read_text().strip() == f"{major}:{minor}":
            return pathlib.Path("/dev") / node.name
    raise RuntimeError(f"no /dev node for hidg {dev}")


def preload(fd: int, report_id: int, data: bytes) -> None:
    """Answer the host's GET_REPORT for report_id from the kernel, now and later."""
    payload = bytes([report_id]) + data
    report = struct.pack("<BBH64s4x", report_id, 0, len(payload), payload)
    fcntl.ioctl(fd, GADGET_HID_WRITE_GET_REPORT, report)


@dataclasses.dataclass(slots=True)
class Pad:
    mode: Mode
    surface: Surface
    slots: list[Contact]
    slot: int = 0
    buttons: int = 0
    dropped: bool = False
    reported: set[int] = dataclasses.field(default_factory=set)

    def touch(self, code: int, value: int) -> None:
        if code == ABS_MT_SLOT:
            self.slot = value
            return
        if not 0 <= self.slot < len(self.slots):
            return
        field = TOUCH_FIELDS.get(code)
        if field is not None:
            setattr(self.slots[self.slot], field, value)

    def key(self, code: int, value: int) -> None:
        # ptp: volume down is the left button, volume up the right one, as
        # they lie under the pad in landscape. apple: the one button.
        bit = {KEY_VOLUMEDOWN: 1, KEY_VOLUMEUP: 2}.get(code)
        if bit is None or value == 2:
            return
        if self.mode is Mode.APPLE:
            bit = 1
        self.buttons = self.buttons | bit if value else self.buttons & ~bit

    def report(self, scan: int, lifted: set[int]) -> bytes:
        contacts = [
            (index, *self.surface.turn(c.x, c.y), c)
            for index, c in enumerate(self.slots)
            if c.tracking >= 0 or index in lifted
        ]
        if self.mode is Mode.PTP:
            return ptp_report(contacts, scan, self.buttons)
        return apple_report(self.surface, contacts, self.buttons)


def run(mode: Mode, orientation: Orientation) -> None:
    touch_path = find_event("himax-touchscreen")
    keys = [find_event("pm8941_resin"), find_event("gpio-keys")]
    touch_fd = os.open(touch_path, os.O_RDONLY | os.O_NONBLOCK)
    surface = surface_of(touch_fd, orientation)
    nslots = absinfo(touch_fd, ABS_MT_SLOT)[2] + 1
    descriptor = ptp_descriptor(surface) if mode is Mode.PTP else apple_descriptor()
    gadget_up(IDENTITIES[mode], descriptor)
    key_fds = [os.open(path, os.O_RDONLY | os.O_NONBLOCK) for path in keys]
    stop = False

    def on_signal(_signum: int, _frame: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        for fd in [touch_fd, *key_fds]:
            fcntl.ioctl(fd, EVIOCGRAB, 1)
        hidg = os.open(hidg_device(), os.O_RDWR | os.O_NONBLOCK)
        if mode is Mode.PTP:
            preload(hidg, 2, bytes([MAX_FINGERS]))
            preload(hidg, 3, bytes(REPORT_LENGTH - 1))
        pad = Pad(mode, surface, [Contact() for _ in range(nslots)])
        selector = selectors.DefaultSelector()
        for fd in [touch_fd, *key_fds]:
            selector.register(fd, selectors.EVENT_READ)
        selector.register(sys.stdin.fileno(), selectors.EVENT_READ)
        print(
            json.dumps({"mode": mode, "hidg": str(hidg_device()), "slots": nslots}),
            flush=True,
        )
        while not stop:
            for key, _ in selector.select(timeout=1.0):
                if key.fd == sys.stdin.fileno():
                    if not os.read(key.fd, 4096):
                        stop = True
                    continue
                pump(key.fd, key.fd == touch_fd, pad, hidg)
    finally:
        with contextlib.suppress(OSError):
            os.close(hidg)
        for fd in [touch_fd, *key_fds]:
            os.close(fd)
        gadget_down()


def pump(fd: int, is_touch: bool, pad: Pad, hidg: int) -> None:
    try:
        data = os.read(fd, EVENT.size * 64)
    except BlockingIOError:
        return
    for sec, usec, kind, code, value in EVENT.iter_unpack(data):
        if kind == EV_ABS and is_touch:
            pad.touch(code, value)
        elif kind == EV_KEY and not is_touch:
            pad.key(code, value)
        elif kind == EV_SYN and code == SYN_DROPPED:
            pad.dropped = True
        elif kind == EV_SYN and code == SYN_REPORT:
            if pad.dropped:
                # Lost events: lift every finger rather than guess.
                pad.dropped = False
                for contact in pad.slots:
                    contact.tracking = -1
            now = {i for i, c in enumerate(pad.slots) if c.tracking >= 0}
            send(hidg, pad.report(sec * 10000 + usec // 100, pad.reported - now))
            pad.reported = now


def send(hidg: int, report: bytes) -> None:
    # A host that is not reading (unplugged, suspended) must not stall touches.
    with contextlib.suppress(OSError):
        os.write(hidg, report)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run", help="be a touchpad until stdin closes")
    run_parser.add_argument("--mode", type=Mode, choices=list(Mode), default=Mode.PTP)
    run_parser.add_argument(
        "--orientation",
        type=Orientation,
        choices=list(Orientation),
        default=Orientation.LANDSCAPE,
    )
    sub.add_parser("down", help="remove a touchpad a crashed run left behind")
    args = parser.parse_args()
    if args.command == "down":
        gadget_down()
        return
    started = time.monotonic()
    try:
        run(args.mode, args.orientation)
    finally:
        print(
            json.dumps(
                {"stopped": True, "seconds": round(time.monotonic() - started, 1)}
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
