"""The evdev bytes of one multitouch tap, for the FP4's touchscreen (/dev/input/event3)."""

from __future__ import annotations

import struct

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SLOT, TRACKING_ID, POS_X, POS_Y = 0x2F, 0x39, 0x35, 0x36
BTN_TOUCH = 0x14A


def event(kind: int, code: int, value: int) -> bytes:
    return struct.pack("<qqHHi", 0, 0, kind, code, value)


def tap(x: int, y: int, tracking: int) -> tuple[bytes, bytes]:
    """The finger-down and finger-up bytes at panel pixel X Y."""
    down = [
        event(EV_ABS, SLOT, 0),
        event(EV_ABS, TRACKING_ID, tracking),
        event(EV_ABS, POS_X, x),
        event(EV_ABS, POS_Y, y),
        event(EV_KEY, BTN_TOUCH, 1),
        event(EV_SYN, 0, 0),
    ]
    up = [
        event(EV_ABS, TRACKING_ID, -1),
        event(EV_KEY, BTN_TOUCH, 0),
        event(EV_SYN, 0, 0),
    ]
    return b"".join(down), b"".join(up)
