"""Turn the FP4 into a USB touchpad for the computer at the other end of the cable.

Runs as root. It adds a function to the USB gadget beside adb, takes the
touchscreen and the volume keys away from the compositor (EVIOCGRAB) and sends
each touch frame to the host. It ends on stdin EOF, SIGTERM or SIGINT and puts
the gadget back as it was.

Modes:
  ptp    a Windows Precision Touchpad on the kernel's f_hid; Linux binds
         hid-multitouch.
  apple  a Magic Trackpad 2 on FunctionFS: Apple's USB ids, its two HID
         interfaces, its feature handshake and its touch frames. macOS binds
         its multitouch trackpad driver, Linux binds hid-magicmouse.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import ctypes
import dataclasses
import enum
import fcntl
import json
import logging
import math
import os
import pathlib
import queue
import selectors
import signal
import struct
import sys
import threading
import time
from typing import TYPE_CHECKING, Final, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterator

GADGET: Final = pathlib.Path("/sys/kernel/config/usb_gadget/g1")
CONFIG: Final = GADGET / "configs/c.1"
HID_FUNCTION: Final = "hid.touchpad"
FFS_FUNCTION: Final = "ffs.mt2"
FFS_MOUNT: Final = pathlib.Path("/dev/usb-ffs/mt2")
SAVED: Final = pathlib.Path("/run/fp4-touchpad.json")

# The panel is 1080x2340 at 410 ppi.
PANEL_MM: Final = (66.9, 145.0)
# Both report formats fit five fingers in one 64-byte packet.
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
MNT_DETACH: Final = 2

LIBC: Final = ctypes.CDLL(None, use_errno=True)
LOG: Final = logging.getLogger("fp4-touchpad")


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
    serial: str | None = None


IDENTITIES: Final = {
    # Linux Foundation, "Multifunction Composite Gadget".
    Mode.PTP: Identity(0x1D6B, 0x0104, 0x0100, "Fairphone", "FP4 Touchpad"),
    # Magic Trackpad 2, Lightning, as ~/Code/diy-magic-trackpad presents it to macOS.
    Mode.APPLE: Identity(
        0x05AC, 0x0265, 0x0871, "Apple Inc.", "Magic Trackpad", "FP4MT2TOUCHPAD"
    ),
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


# ---- ptp -------------------------------------------------------------------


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


# ---- Magic Trackpad 2 ------------------------------------------------------
#
# Descriptors, the 0xDB blob, the feature handshake and the frame format come
# from ~/Code/diy-magic-trackpad (firmware/esp32s3_touch_probe), which captured
# them from a real trackpad and drives macOS with them.

MT2_TRACKPAD_DESCRIPTOR: Final = bytes.fromhex(
    "0501 0902 a101 0901 a100 0509 1901 2903 1500 2501"
    "8502 9503 7501 8102 9501 7505 8101 0501 0930 0931"
    "1581 257f 7508 9502 8106 9504 7508 8101 c0 c0"
    "050d 0905 a101 0600ff 090c 1500 26ff00 7508 9510 853f 8122 c0"
    "0600ff 090c a101 0600ff 090c 1500 26ff00 8544 7508 966b05 8100 c0"
)
MT2_ACTUATOR_DESCRIPTOR: Final = bytes.fromhex(
    "0600ff 090d a101 0600ff 090d 1500 26ff00 7508 853f 960f00 8102"
    "090d 8553 963f00 9102 c0"
)
MT2_REPORT_DESCRIPTORS: Final = (MT2_TRACKPAD_DESCRIPTOR, MT2_ACTUATOR_DESCRIPTOR)
MT2_PROPERTIES: Final = bytes.fromhex(
    "01 02 00 d1 81 0f 00 d3 01 16 1e 05 15 00 14 1e"
    "62 05 00 00 01 00 10 00 d0 02 01 00 14 01 00 1e"
    "00 02 14 02 01 0e 02 00 07 00 a1 00 00 05 00 fa"
    "01 11 00 d9 f0 3c 00 00 20 2b 00 00 44 e3 52"
    "ff bd 1e e4 26"
    "05 00 7f 00 00 00 00"
)
# Sent while the host has not turned multitouch on, to wake its driver.
MT2_IDLE_FRAME: Final = bytes.fromhex(
    "02 00 00 00 00 00 00 00 31 00 00 88"
    "af db 00 00 00 00 00 00 85"
    "da ff 00 00 00 00 00 00 08"
)
# hid-magicmouse takes the touch report only from an interface with the mouse
# protocol (HID_TYPE_USBMOUSE); the reference firmware sends 0 to macOS.
MT2_TRACKPAD_PROTOCOL: Final = 2
# Touch major, minor and size, as the reference sends them.
MT2_FINGER_SHAPE: Final = bytes.fromhex("665817")
# A real trackpad's resting finger; macOS reads less than 0x19 as hovering.
MT2_LIGHT_PRESSURE: Final = 0x25
MT2_FINGER_INDEX: Final = 2
# Index, middle, ring, little, thumb.
MT2_FINGER_KINDS: Final = (2, 3, 4, 5, 1)
MT2_MAX_ID: Final = 15
# A finger held still: the touchscreen sends nothing, the reference repeats
# its frame about every 10 ms.
MT2_HOLD_EVERY: Final = 0.010
# A press, as VoodooInput reports one under the button.
MT2_CLICK_PRESSURE: Final = 120
# Taps, from ELAN-Magic-Trackpad's tap engine: the phone clicks on a tap
# itself, so the Mac needs no "Tap to click", which its own trackpad shares.
TAP_MAX: Final = 0.180
TAP_TOTAL: Final = 0.300
TAP_MAX_MOVE_MM: Final = 1.5
TAP_PRESS: Final = 0.030
MT2_IDLE_EVERY: Final = 0.020

# Magic Trackpad 2 surface, from hid-magicmouse: 160 x 114.9 mm.
APPLE_X: Final = (-3678, 3934)
APPLE_Y: Final = (-2478, 2587)
APPLE_MM: Final = (160.0, 114.9)


class TouchState(enum.IntEnum):
    CLEARED = 0
    START = 3
    ACTIVE = 4
    STOP = 7


@dataclasses.dataclass(frozen=True, slots=True)
class Mt2Finger:
    """x right, y up, in Apple units; ident is the finger's slot."""

    x: int
    y: int
    state: TouchState
    ident: int
    kind: int = MT2_FINGER_INDEX
    pressure: int = MT2_LIGHT_PRESSURE


def apple_point(surface: Surface, x: int, y: int) -> tuple[int, int]:
    """Pad point to Apple units (y down), at the phone's real size, centred."""
    per_mm_x = (APPLE_X[1] - APPLE_X[0]) / APPLE_MM[0]
    per_mm_y = (APPLE_Y[1] - APPLE_Y[0]) / APPLE_MM[1]
    mid_x = (APPLE_X[0] + APPLE_X[1]) / 2
    mid_y = (APPLE_Y[0] + APPLE_Y[1]) / 2
    ax = mid_x + (x / surface.width - 0.5) * surface.width_mm * per_mm_x
    ay = mid_y + (y / surface.height - 0.5) * surface.height_mm * per_mm_y
    return round(ax), round(ay)


def mt2_finger(finger: Mt2Finger) -> bytes:
    lifted = finger.state is TouchState.STOP
    word = (
        finger.x & 0x1FFF
        | (finger.y & 0x1FFF) << 13
        | (finger.kind & 0x7) << 26
        | (finger.state & 0x7) << 29
    )
    return (
        struct.pack("<I", word)
        + (bytes(3) if lifted else MT2_FINGER_SHAPE)
        + bytes([0 if lifted else finger.pressure & 0xFF, finger.ident & 0xF | 0x80])
    )


def mt2_timestamp(monotonic_ns: int) -> bytes:
    """Header bytes 9-11: milliseconds from bit 3 (21 bits), the low 3 bits 4.

    macOS drops every gesture after one goes backwards. The layout follows
    ELAN-Magic-Trackpad's encoder; the reference firmware's u16 plus 0x88
    only matches it by chance.
    """
    field = (monotonic_ns // 1_000_000 << 3 | 4) & 0xFFFFFF
    return field.to_bytes(3, "little")


def mt2_frame(timestamp: bytes, button: bool, fingers: list[Mt2Finger]) -> bytes:
    # Byte 7 is 3 while a finger or the button is down, else 2; a frame of
    # STOP records alone is not touching.
    down = any(f.state not in (TouchState.STOP, TouchState.CLEARED) for f in fingers)
    touching = 3 if down or button else 2
    header = bytes([0x02, int(button), 0, 0, 0, 0, 0, touching, 0x31]) + timestamp
    return header + b"".join(mt2_finger(f) for f in fingers)


def mt2_idle_frame(timestamp: bytes) -> bytes:
    return MT2_IDLE_FRAME[:9] + timestamp + MT2_IDLE_FRAME[12:]


def lift_tail(
    now: float, stopped: list[Mt2Finger]
) -> list[tuple[float, list[Mt2Finger]]]:
    """Frames after the last finger's STOP frame; macOS times taps on the empty ones."""
    cleared = [
        dataclasses.replace(stopped[0], kind=0, state=TouchState.CLEARED),
        *stopped[1:],
    ]
    tail: list[tuple[float, list[Mt2Finger]]] = [
        (now + 0.010, stopped),
        (now + 0.010, cleared),
        (now + 0.020, []),
    ]
    tail += [(now + 0.020 + 0.008 * k, []) for k in range(1, 31)]
    return tail


Scheduled = tuple[float, list[Mt2Finger], bool | None]
"""A frame due at a time; its button, or None for the pad's button then."""


@dataclasses.dataclass(slots=True)
class TapWatch:
    """Tells a tap from the frames of one touch, first finger down to last up."""

    started: float | None = None
    last_down: float = 0.0
    most: int = 0
    moved: bool = False
    origins: dict[int, tuple[int, int]] = dataclasses.field(default_factory=dict)

    def see(self, fingers: list[Mt2Finger], now: float) -> int:
        """The fingers of a tap this frame ends, else 0."""
        limit = TAP_MAX_MOVE_MM * (APPLE_X[1] - APPLE_X[0]) / APPLE_MM[0]
        for f in fingers:
            if f.state is TouchState.START:
                if self.started is None:
                    self.started = now
                self.last_down = now
                self.origins[f.ident] = (f.x, f.y)
            ox, oy = self.origins.get(f.ident, (f.x, f.y))
            if math.hypot(f.x - ox, f.y - oy) > limit:
                self.moved = True
        down = [f for f in fingers if f.state is not TouchState.STOP]
        self.most = max(self.most, len(down))
        if down or self.started is None:
            return 0
        tap = (
            not self.moved
            and now - self.last_down <= TAP_MAX
            and now - self.started <= TAP_TOTAL
            and self.most <= 2
        )
        most = self.most
        self.started, self.most, self.moved = None, 0, False
        self.origins.clear()
        return most if tap else 0


def click_tail(now: float, stopped: list[Mt2Finger]) -> list[Scheduled]:
    """A tap's fingers pressed down at their last place, let go, then lifted."""
    pressed = [
        dataclasses.replace(f, state=TouchState.ACTIVE, pressure=MT2_CLICK_PRESSURE)
        for f in stopped
    ]
    resting = [dataclasses.replace(f, state=TouchState.ACTIVE) for f in stopped]
    frames: list[Scheduled] = [
        (now + step, pressed, True) for step in (0.0, 0.010, 0.020)
    ]
    frames.append((now + TAP_PRESS, resting, False))
    lift_at = now + TAP_PRESS + 0.010
    frames.append((lift_at, stopped, False))
    frames += [(due, f, None) for due, f in lift_tail(lift_at, stopped)]
    return frames


@dataclasses.dataclass(slots=True)
class AppleFeatures:
    """Feature reports the host sets and reads back during the handshake."""

    selector: bytes = b"\x99\x00\x02\x00"
    f99: bytes = bytes(2)
    multitouch: bool = False
    actuator: dict[int, bytes] = dataclasses.field(default_factory=dict)


def overlay(old: bytes, new: bytes) -> bytes:
    return new[: len(old)] + old[len(new) :]


def apple_get_feature(
    features: AppleFeatures, interface: int, rid: int
) -> bytes | None:
    if interface == 0:
        return {
            0x00: b"\x01",
            0x01: features.selector,
            0x02: bytes([features.multitouch]),
            0xDB: MT2_PROPERTIES,
            0x99: features.f99,
        }.get(rid)
    if interface == 1:
        return features.actuator.get(rid) or None
    return None


def apple_set_feature(
    features: AppleFeatures, interface: int, rid: int, payload: bytes
) -> None:
    """payload is without the report id."""
    if interface == 1 and 0x21 <= rid <= 0x24:
        features.actuator[rid] = payload[:16]
    if interface != 0:
        return
    if rid == 0x01:
        # A selector: which feature the host reads next, and its length.
        if len(payload) == 1 or (len(payload) >= 2 and payload[0] == 0x01):
            sub = payload[-1] if len(payload) == 1 else payload[1]
            length = {0xDB: len(MT2_PROPERTIES), 0x99: len(features.f99)}.get(sub, 0)
            features.selector = bytes([sub, 0]) + u16(length)
        else:
            features.selector = overlay(features.selector, payload)
    elif rid == 0x02:
        features.multitouch = bool(payload) and payload[0] != 0
    elif rid == 0x99:
        features.f99 = overlay(features.f99, payload)


USB_DIR_IN: Final = 0x80
USB_TYPE_MASK, USB_TYPE_STANDARD, USB_TYPE_CLASS = 0x60, 0x00, 0x20
USB_REQ_GET_DESCRIPTOR: Final = 0x06
HID_DT_HID, HID_DT_REPORT = 0x21, 0x22
HID_GET_REPORT, HID_GET_IDLE, HID_GET_PROTOCOL = 0x01, 0x02, 0x03
HID_SET_REPORT: Final = 0x09
HID_FEATURE_REPORT: Final = 3


@dataclasses.dataclass(frozen=True, slots=True)
class Setup:
    request_type: int
    request: int
    value: int
    index: int
    length: int


def hid_class_descriptor(report_length: int) -> bytes:
    return struct.pack(
        "<BBHBBBH", 9, HID_DT_HID, 0x0111, 0, 1, HID_DT_REPORT, report_length
    )


def control_in(features: AppleFeatures, setup: Setup) -> bytes | None:
    """The data stage of an IN request to one of the two interfaces; None stalls."""
    interface = setup.index & 0xFF
    if interface >= len(MT2_REPORT_DESCRIPTORS):
        return None
    kind = setup.request_type & USB_TYPE_MASK
    if kind == USB_TYPE_STANDARD and setup.request == USB_REQ_GET_DESCRIPTOR:
        descriptor = MT2_REPORT_DESCRIPTORS[interface]
        return {
            HID_DT_REPORT: descriptor,
            HID_DT_HID: hid_class_descriptor(len(descriptor)),
        }.get(setup.value >> 8)
    if kind != USB_TYPE_CLASS:
        return None
    if setup.request == HID_GET_REPORT:
        rid = setup.value & 0xFF
        if setup.value >> 8 != HID_FEATURE_REPORT:
            return None
        data = apple_get_feature(features, interface, rid)
        if data is None:
            return None
        return (bytes([rid]) if rid else b"") + data
    return {HID_GET_IDLE: b"\x00", HID_GET_PROTOCOL: b"\x01"}.get(setup.request)


def control_out(features: AppleFeatures, setup: Setup, data: bytes) -> None:
    """An OUT request's data; every OUT request is acknowledged."""
    kind = setup.request_type & USB_TYPE_MASK
    if kind != USB_TYPE_CLASS or setup.request != HID_SET_REPORT:
        return
    if setup.value >> 8 != HID_FEATURE_REPORT:
        return
    rid = setup.value & 0xFF
    if rid and len(data) >= 2 and data[0] == rid:
        data = data[1:]
    apple_set_feature(features, setup.index & 0xFF, rid, data)


# ---- FunctionFS ------------------------------------------------------------

FUNCTIONFS_DESCRIPTORS_MAGIC_V2, FUNCTIONFS_STRINGS_MAGIC = 3, 2
FUNCTIONFS_HAS_FS_DESC, FUNCTIONFS_HAS_HS_DESC, FUNCTIONFS_HAS_SS_DESC = 1, 2, 4
FUNCTIONFS_ALL_CTRL_RECIP: Final = 64
FFS_BIND, FFS_UNBIND, FFS_ENABLE, FFS_DISABLE, FFS_SETUP = 0, 1, 2, 3, 4
FFS_EVENT: Final = struct.Struct("<BBHHHB3x")
FFS_STRINGS: Final = ("Magic Trackpad", "Magic Trackpad Actuator")


def usb_interface(number: int, endpoints: int, protocol: int, string: int) -> bytes:
    return bytes([9, 4, number, 0, endpoints, 3, 0, protocol, string])


def usb_endpoint(address: int, interval: int) -> bytes:
    return struct.pack("<BBBBHB", 7, 5, address, 3, REPORT_LENGTH, interval)


SS_COMPANION: Final = struct.pack("<BBBBH", 6, 0x30, 0, 0, REPORT_LENGTH)


def ffs_descriptors(protocol: int = MT2_TRACKPAD_PROTOCOL) -> bytes:
    """Full, high and super speed; endpoint files ep1, ep2, ep3 are 0x81, 0x02, 0x82.

    Every interval is 1 ms: bInterval counts frames at full speed and is an
    exponent of 125 us microframes above it.
    """

    def speed(interval: int, companion: bool) -> list[bytes]:
        comp = [SS_COMPANION] if companion else []
        return [
            usb_interface(0, 1, protocol, 1),
            hid_class_descriptor(len(MT2_TRACKPAD_DESCRIPTOR)),
            usb_endpoint(0x81, interval),
            *comp,
            usb_interface(1, 2, 0, 2),
            hid_class_descriptor(len(MT2_ACTUATOR_DESCRIPTOR)),
            usb_endpoint(0x02, interval),
            *comp,
            usb_endpoint(0x82, interval),
            *comp,
        ]

    speeds = [speed(1, False), speed(4, False), speed(4, True)]
    body = b"".join(b"".join(s) for s in speeds)
    flags = (
        FUNCTIONFS_HAS_FS_DESC
        | FUNCTIONFS_HAS_HS_DESC
        | FUNCTIONFS_HAS_SS_DESC
        | FUNCTIONFS_ALL_CTRL_RECIP
    )
    head = struct.pack(
        "<6I",
        FUNCTIONFS_DESCRIPTORS_MAGIC_V2,
        24 + len(body),
        flags,
        *(len(s) for s in speeds),
    )
    return head + body


def ffs_strings() -> bytes:
    body = u16(0x0409) + b"".join(s.encode() + b"\0" for s in FFS_STRINGS)
    return (
        struct.pack(
            "<4I", FUNCTIONFS_STRINGS_MAGIC, 16 + len(body), len(FFS_STRINGS), 1
        )
        + body
    )


class Mt2Usb:
    """The two interfaces' endpoints: ep0 requests here, the rest on threads.

    An FFS endpoint write blocks until the host polls, so frames go through a
    short queue that drops its oldest frame when the host stops reading.
    """

    def __init__(self, ep0: int, ep_in: int, ep_out: int) -> None:
        self.ep0 = ep0
        self.ep_in = ep_in
        self.ep_out = ep_out
        self.features = AppleFeatures()
        self.enabled = threading.Event()
        self.stopping = threading.Event()
        self.frames: queue.Queue[bytes] = queue.Queue(maxsize=8)
        self.last_sent = 0.0
        self.threads = [
            threading.Thread(target=self.write_frames, daemon=True),
            threading.Thread(target=self.drain_out, daemon=True),
        ]
        for thread in self.threads:
            thread.start()

    def send(self, frame: bytes) -> None:
        if not self.enabled.is_set():
            return
        self.last_sent = time.monotonic()
        try:
            self.frames.put_nowait(frame)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self.frames.get_nowait()
            with contextlib.suppress(queue.Full):
                self.frames.put_nowait(frame)

    def write_frames(self) -> None:
        written = 0
        while (frame := self.frames.get()) and not self.stopping.is_set():
            try:
                os.write(self.ep_in, frame)
            except OSError as error:
                LOG.debug("frame not written: %s", error)
                continue
            written += 1
            if written & (written - 1) == 0:
                LOG.debug("frames written: %d, last %s", written, frame.hex())

    def drain_out(self) -> None:
        # The Actuator's output reports (0x53, haptics) are read and dropped.
        while not self.stopping.is_set():
            if not self.enabled.wait(timeout=1.0):
                continue
            try:
                os.read(self.ep_out, REPORT_LENGTH)
            except OSError:
                # Disabled or unbound: reads fail at once and nothing signals
                # the next enable on this file, so wait a little.
                self.stopping.wait(0.1)

    def ep0_ready(self) -> None:
        data = os.read(self.ep0, FFS_EVENT.size * 8)
        for request_type, request, value, index, length, kind in FFS_EVENT.iter_unpack(
            data
        ):
            LOG.debug("ep0 event %d", kind)
            if kind == FFS_ENABLE:
                self.enabled.set()
            elif kind in (FFS_DISABLE, FFS_UNBIND):
                self.enabled.clear()
                self.features = AppleFeatures()
            elif kind == FFS_SETUP:
                self.control(Setup(request_type, request, value, index, length))

    def control(self, setup: Setup) -> None:
        # A read or write in the wrong direction makes f_fs stall the request.
        if setup.request_type & USB_DIR_IN:
            reply = control_in(self.features, setup)
            LOG.debug(
                "IN %s -> %s",
                setup,
                "stall" if reply is None else reply[: setup.length].hex(),
            )
            with contextlib.suppress(OSError):
                if reply is None:
                    os.read(self.ep0, 0)
                else:
                    os.write(self.ep0, reply[: setup.length])
            return
        with contextlib.suppress(OSError):
            data = os.read(self.ep0, setup.length)
            LOG.debug("OUT %s %s", setup, data.hex())
            control_out(self.features, setup, data)

    def close(self) -> None:
        self.stopping.set()
        unbind()
        self.frames.put(b"")
        for thread in self.threads:
            thread.join(timeout=1.0)
        for fd in (self.ep_in, self.ep_out, self.ep0):
            os.close(fd)


# ---- gadget ----------------------------------------------------------------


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


def unbind() -> None:
    # Writing "" to an unbound gadget fails with ENODEV.
    if (GADGET / "UDC").read_text().strip():
        write(GADGET / "UDC", "")


IDENTITY_FILES: Final = ("idVendor", "idProduct", "bcdDevice")
STRING_FILES: Final = ("manufacturer", "product", "serialnumber")


def strings_dir() -> pathlib.Path:
    return GADGET / "strings/0x409"


def libc_call(result: int, what: str) -> None:
    if result != 0:
        errno = ctypes.get_errno()
        raise OSError(errno, f"{what}: {os.strerror(errno)}")


def gadget_down() -> None:
    """Remove the touchpad function and restore the saved identity."""
    names = (HID_FUNCTION, FFS_FUNCTION)
    links = [CONFIG / n for n in names if (CONFIG / n).is_symlink()]
    functions = [
        GADGET / "functions" / n for n in names if (GADGET / "functions" / n).exists()
    ]
    mounted = FFS_MOUNT.is_mount()
    if not links and not functions and not mounted and not SAVED.exists():
        return
    unbind()
    for link in links:
        link.unlink()
    if mounted:
        libc_call(LIBC.umount2(bytes(FFS_MOUNT), MNT_DETACH), f"umount {FFS_MOUNT}")
    for function in functions:
        function.rmdir()
    if SAVED.exists():
        saved = json.loads(SAVED.read_text())
        for key in IDENTITY_FILES:
            write(GADGET / key, saved[key])
        for key in STRING_FILES:
            if key in saved:
                write(strings_dir() / key, saved[key])
        for name, target in saved.get("links", {}).items():
            if not (CONFIG / name).is_symlink():
                (CONFIG / name).symlink_to(target)
        SAVED.unlink()
    write(GADGET / "UDC", udc())


def gadget_identity(identity: Identity) -> None:
    """Unbind the gadget and give it the identity; gadget_down restores the old one."""
    gadget_down()
    saved = {key: (GADGET / key).read_text().strip() for key in IDENTITY_FILES}
    saved |= {key: (strings_dir() / key).read_text().strip() for key in STRING_FILES}
    SAVED.write_text(json.dumps(saved))
    unbind()
    write(GADGET / "idVendor", f"0x{identity.vendor:04x}")
    write(GADGET / "idProduct", f"0x{identity.product:04x}")
    write(GADGET / "bcdDevice", f"0x{identity.device:04x}")
    write(strings_dir() / "manufacturer", identity.manufacturer)
    write(strings_dir() / "product", identity.name)
    if identity.serial is not None:
        write(strings_dir() / "serialnumber", identity.serial)


def gadget_bind(function: pathlib.Path, alone: bool = False) -> None:
    """Put the function first in the configuration, so it is interface 0, and bind.

    alone leaves the other functions (adb) out until gadget_down.
    """
    others = [(p, p.resolve()) for p in sorted(CONFIG.iterdir()) if p.is_symlink()]
    for link, _ in others:
        link.unlink()
    (CONFIG / function.name).symlink_to(function)
    # configfs resolves a link target from the caller's directory, so absolute.
    if alone:
        saved = json.loads(SAVED.read_text())
        saved["links"] = {link.name: str(target) for link, target in others}
        SAVED.write_text(json.dumps(saved))
    else:
        for link, target in others:
            link.symlink_to(target)
    write(GADGET / "UDC", udc())


def hidg_device() -> pathlib.Path:
    dev = (GADGET / "functions" / HID_FUNCTION / "dev").read_text().strip()
    for node in pathlib.Path("/sys/class/hidg").iterdir():
        if (node / "dev").read_text().strip() == dev:
            return pathlib.Path("/dev") / node.name
    raise RuntimeError(f"no /dev node for hidg {dev}")


def preload(fd: int, report_id: int, data: bytes) -> None:
    """Answer the host's GET_REPORT for report_id from the kernel, now and later."""
    payload = bytes([report_id]) + data
    report = struct.pack("<BBH64s4x", report_id, 0, len(payload), payload)
    fcntl.ioctl(fd, GADGET_HID_WRITE_GET_REPORT, report)


# ---- touch loop ------------------------------------------------------------


@dataclasses.dataclass(slots=True)
class Pad:
    mode: Mode
    surface: Surface
    slots: list[Contact]
    slot: int = 0
    buttons: int = 0
    dropped: bool = False
    reported: set[int] = dataclasses.field(default_factory=set)
    # apple: each finger's type, kept from its START to its STOP.
    kinds: dict[int, int] = dataclasses.field(default_factory=dict)
    # apple: each touch's id, 1 to 15 in turn, as VoodooInput and ELAN hand out.
    ids: dict[int, int] = dataclasses.field(default_factory=dict)
    next_id: int = 1
    pressure: int = MT2_LIGHT_PRESSURE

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

    def contacts(self, lifted: set[int]) -> list[tuple[int, int, int, Contact]]:
        return [
            (index, *self.surface.turn(c.x, c.y), c)
            for index, c in enumerate(self.slots)
            if c.tracking >= 0 or index in lifted
        ]

    def take_id(self) -> int:
        for _ in range(MT2_MAX_ID):
            ident, self.next_id = self.next_id, self.next_id % MT2_MAX_ID + 1
            if ident not in self.ids.values():
                return ident
        return self.next_id

    def mt2_fingers(self, lifted: set[int]) -> list[Mt2Finger]:
        fingers = []
        for slot, x, y, contact in self.contacts(lifted)[:MAX_FINGERS]:
            if contact.tracking < 0:
                state = TouchState.STOP
            elif slot in self.reported:
                state = TouchState.ACTIVE
            else:
                state = TouchState.START
            if slot not in self.kinds:
                free = [k for k in MT2_FINGER_KINDS if k not in self.kinds.values()]
                self.kinds[slot] = free[0] if free else MT2_FINGER_INDEX
            if slot not in self.ids:
                self.ids[slot] = self.take_id()
            kind, ident = self.kinds[slot], self.ids[slot]
            if state is TouchState.STOP:
                del self.kinds[slot], self.ids[slot]
            ax, ay = apple_point(self.surface, x, y)
            fingers.append(Mt2Finger(ax, -ay, state, ident, kind, self.pressure))
        return fingers


class Sink(Protocol):
    def frame(self, pad: Pad, lifted: set[int], scan: int) -> None: ...
    def fds(self) -> list[int]: ...
    def ready(self, fd: int) -> None: ...
    def timeout(self, now: float) -> float | None: ...
    def tick(self, now: float) -> None: ...
    def close(self) -> None: ...


@dataclasses.dataclass(slots=True)
class HidSink:
    hidg: int

    def frame(self, pad: Pad, lifted: set[int], scan: int) -> None:
        # A host that is not reading (unplugged, suspended) must not stall touches.
        with contextlib.suppress(OSError):
            os.write(self.hidg, ptp_report(pad.contacts(lifted), scan, pad.buttons))

    def fds(self) -> list[int]:
        return []

    def ready(self, fd: int) -> None:
        pass

    def timeout(self, now: float) -> float | None:
        return None

    def tick(self, now: float) -> None:
        pass

    def close(self) -> None:
        os.close(self.hidg)


@dataclasses.dataclass(slots=True)
class Mt2Sink:
    usb: Mt2Usb
    button: bool = False
    tap_click: bool = True
    tail: collections.deque[Scheduled] = dataclasses.field(
        default_factory=collections.deque
    )
    held: list[Mt2Finger] = dataclasses.field(default_factory=list)
    taps: TapWatch = dataclasses.field(default_factory=TapWatch)

    def emit(self, fingers: list[Mt2Finger], button: bool | None = None) -> None:
        pressed = self.button if button is None else button
        frame = mt2_frame(mt2_timestamp(time.monotonic_ns()), pressed, fingers)
        if any(f.state is not TouchState.ACTIVE for f in fingers):
            LOG.debug("touch frame %s", frame.hex())
        self.usb.send(frame)

    def frame(self, pad: Pad, lifted: set[int], scan: int) -> None:
        fingers = pad.mt2_fingers(lifted)
        self.button = bool(pad.buttons)
        self.tail.clear()
        now = time.monotonic()
        tapped = self.taps.see(fingers, now)
        self.held = [
            dataclasses.replace(f, state=TouchState.ACTIVE)
            for f in fingers
            if f.state is not TouchState.STOP
        ]
        if tapped and self.tap_click and not self.button:
            self.tail.extend(click_tail(now, fingers))
            self.tick(now)
            return
        self.emit(fingers)
        if lifted and all(f.state is TouchState.STOP for f in fingers):
            self.tail.extend((due, f, None) for due, f in lift_tail(now, fingers))

    def fds(self) -> list[int]:
        return [self.usb.ep0]

    def ready(self, fd: int) -> None:
        self.usb.ep0_ready()

    def holding(self) -> bool:
        # send() drops frames while disabled, which would leave last_sent behind.
        return bool(self.held) and self.usb.enabled.is_set()

    def idling(self) -> bool:
        return self.usb.enabled.is_set() and not self.usb.features.multitouch

    def timeout(self, now: float) -> float | None:
        due = [self.tail[0][0]] if self.tail else []
        if self.holding():
            due.append(self.usb.last_sent + MT2_HOLD_EVERY)
        if self.idling():
            due.append(self.usb.last_sent + MT2_IDLE_EVERY)
        return max(0.0, min(due) - now) if due else None

    def tick(self, now: float) -> None:
        while self.tail and self.tail[0][0] <= now:
            _, fingers, button = self.tail.popleft()
            self.emit(fingers, button)
        if self.holding() and now - self.usb.last_sent >= MT2_HOLD_EVERY:
            self.emit(self.held)
        if self.idling() and now - self.usb.last_sent >= MT2_IDLE_EVERY:
            self.usb.send(mt2_idle_frame(mt2_timestamp(time.monotonic_ns())))

    def close(self) -> None:
        self.usb.close()


def start_ptp(surface: Surface) -> HidSink:
    gadget_identity(IDENTITIES[Mode.PTP])
    function = GADGET / "functions" / HID_FUNCTION
    function.mkdir()
    write(function / "protocol", "0")
    write(function / "subclass", "0")
    write(function / "report_length", str(REPORT_LENGTH))
    # Without an OUT endpoint f_hid accepts SET_REPORT on ep0, which
    # hid-multitouch sends to pick input mode.
    write(function / "no_out_endpoint", "1")
    write(function / "report_desc", ptp_descriptor(surface))
    gadget_bind(function)
    hidg = os.open(hidg_device(), os.O_RDWR | os.O_NONBLOCK)
    preload(hidg, 2, bytes([MAX_FINGERS]))
    preload(hidg, 3, bytes(REPORT_LENGTH - 1))
    return HidSink(hidg)


def start_apple(options: AppleOptions) -> Mt2Sink:
    gadget_identity(IDENTITIES[Mode.APPLE])
    function = GADGET / "functions" / FFS_FUNCTION
    function.mkdir()
    FFS_MOUNT.mkdir(parents=True, exist_ok=True)
    instance = FFS_FUNCTION.removeprefix("ffs.").encode()
    libc_call(
        LIBC.mount(instance, bytes(FFS_MOUNT), b"functionfs", 0, None),
        f"mount {FFS_MOUNT}",
    )
    ep0 = os.open(FFS_MOUNT / "ep0", os.O_RDWR)
    os.write(ep0, ffs_descriptors(options.protocol))
    os.write(ep0, ffs_strings())
    ep_in = os.open(FFS_MOUNT / "ep1", os.O_RDWR)
    ep_out = os.open(FFS_MOUNT / "ep2", os.O_RDWR)
    # ep3, the Actuator's IN endpoint, never sends.
    gadget_bind(function, options.alone)
    return Mt2Sink(Mt2Usb(ep0, ep_in, ep_out), tap_click=options.tap_click)


@dataclasses.dataclass(frozen=True, slots=True)
class AppleOptions:
    protocol: int = MT2_TRACKPAD_PROTOCOL
    alone: bool = False
    pressure: int = MT2_LIGHT_PRESSURE
    tap_click: bool = True


BACKLIGHTS: Final = pathlib.Path("/sys/class/backlight")


@contextlib.contextmanager
def darkened() -> Iterator[None]:
    """Backlight 0 inside, its level back after, however the run ends.

    Here and not in the shell: a locked desk refuses the shell's logind
    call, and the lock is what ends the run.
    """
    lights = [light / "brightness" for light in BACKLIGHTS.iterdir()]
    levels = [light.read_text().strip() for light in lights]
    try:
        for light in lights:
            write(light, "0")
        yield
    finally:
        for light, level in zip(lights, levels, strict=True):
            write(light, level)


def run(mode: Mode, orientation: Orientation, apple: AppleOptions, dark: bool) -> None:
    touch_path = find_event("himax-touchscreen")
    keys = [find_event("pm8941_resin"), find_event("gpio-keys")]
    touch_fd = os.open(touch_path, os.O_RDONLY | os.O_NONBLOCK)
    surface = surface_of(touch_fd, orientation)
    nslots = absinfo(touch_fd, ABS_MT_SLOT)[2] + 1
    key_fds = [os.open(path, os.O_RDONLY | os.O_NONBLOCK) for path in keys]
    stop = False

    def on_signal(_signum: int, _frame: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    sink: Sink | None = None
    stack = contextlib.ExitStack()
    try:
        if dark:
            stack.enter_context(darkened())
        sink = start_ptp(surface) if mode is Mode.PTP else start_apple(apple)
        for fd in [touch_fd, *key_fds]:
            fcntl.ioctl(fd, EVIOCGRAB, 1)
        pad = Pad(mode, surface, [Contact() for _ in range(nslots)])
        pad.pressure = apple.pressure
        selector = selectors.DefaultSelector()
        for fd in [touch_fd, *key_fds, *sink.fds()]:
            selector.register(fd, selectors.EVENT_READ)
        selector.register(sys.stdin.fileno(), selectors.EVENT_READ)
        print(json.dumps({"mode": mode, "slots": nslots}), flush=True)
        while not stop:
            timeout = sink.timeout(time.monotonic())
            for key, _ in selector.select(timeout=1.0 if timeout is None else timeout):
                if key.fd == sys.stdin.fileno():
                    if not os.read(key.fd, 4096):
                        stop = True
                elif key.fd in sink.fds():
                    sink.ready(key.fd)
                else:
                    pump(key.fd, key.fd == touch_fd, pad, sink)
            sink.tick(time.monotonic())
    finally:
        if sink is not None:
            sink.close()
        for fd in [touch_fd, *key_fds]:
            os.close(fd)
        gadget_down()
        stack.close()


def pump(fd: int, is_touch: bool, pad: Pad, sink: Sink) -> None:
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
            sink.frame(pad, pad.reported - now, sec * 10000 + usec // 100)
            pad.reported = now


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
    run_parser.add_argument(
        "--protocol",
        type=int,
        default=MT2_TRACKPAD_PROTOCOL,
        help="apple: the trackpad interface's protocol (2 mouse, 0 none)",
    )
    run_parser.add_argument(
        "--pressure",
        type=lambda v: int(v, 0),
        default=MT2_LIGHT_PRESSURE,
        help="apple: the pressure each finger reports (0-255)",
    )
    run_parser.add_argument(
        "--no-tap-click",
        action="store_true",
        help="apple: leave taps to the Mac's own Tap to click",
    )
    run_parser.add_argument(
        "--alone", action="store_true", help="apple: leave adb out while it runs"
    )
    run_parser.add_argument(
        "--dark",
        action="store_true",
        help="backlight off while it runs, back to its level after",
    )
    run_parser.add_argument(
        "--verbose", action="store_true", help="log USB requests to stderr"
    )
    sub.add_parser("down", help="remove a touchpad a crashed run left behind")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", False) else logging.WARNING,
        format="%(relativeCreated)d %(message)s",
    )
    if args.command == "down":
        gadget_down()
        return
    started = time.monotonic()
    try:
        run(
            args.mode,
            args.orientation,
            AppleOptions(
                args.protocol, args.alone, args.pressure, not args.no_tap_click
            ),
            args.dark,
        )
    finally:
        print(
            json.dumps(
                {"stopped": True, "seconds": round(time.monotonic() - started, 1)}
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
