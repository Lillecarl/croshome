from __future__ import annotations

import dataclasses

import touchpad as t

SURFACE = t.Surface(2340, 1080, 145.0, 66.9, True)


def test_touch_fields_name_contact_fields() -> None:
    fields = {f.name for f in dataclasses.fields(t.Contact)}
    assert set(t.TOUCH_FIELDS.values()) == fields


def magicmouse_decode(tdata: bytes) -> tuple[int, int, int, bool]:
    """hid-magicmouse's Magic Trackpad 2 finger decode, in Python."""

    def s32(v: int) -> int:
        v &= 0xFFFFFFFF
        return v - (1 << 32) if v & 0x80000000 else v

    x = s32(tdata[1] << 27 | tdata[0] << 19) >> 19
    y = -(s32(tdata[3] << 30 | tdata[2] << 22 | tdata[1] << 14) >> 19)
    return tdata[8] & 0xF, x, y, (tdata[3] & 0xC0) == 0x80


def test_apple_report_decodes_as_hid_magicmouse_reads_it() -> None:
    contact = t.Contact(tracking=7, major=10, pressure=20)
    corners = [(0, 0), (2340, 1080), (1170, 540)]
    for slot, (x, y) in enumerate(corners):
        report = t.apple_report(SURFACE, [(slot, x, y, contact)], 1)
        assert len(report) == 12 + 9
        assert report[0] == 0x02 and report[1] == 1
        decoded = magicmouse_decode(report[12:])
        ax, ay = t.apple_point(SURFACE, x, y)
        assert decoded == (slot, ax, ay, True)
        assert t.APPLE_X[0] <= ax <= t.APPLE_X[1]
        assert t.APPLE_Y[0] <= ay <= t.APPLE_Y[1]


def test_apple_report_leaves_out_lifted_fingers() -> None:
    lifted = t.Contact(tracking=-1)
    assert len(t.apple_report(SURFACE, [(0, 5, 5, lifted)], 0)) == 12


def test_ptp_report_counts_a_lifting_finger() -> None:
    down = t.Contact(tracking=3)
    up = t.Contact(tracking=-1)
    report = t.ptp_report([(0, 100, 200, down), (1, 300, 400, up)], 0x12345, 0b10)
    assert len(report) == 1 + 6 * t.MAX_FINGERS + 4
    assert report[1:7] == bytes([0b11, 0, 100, 0, 200, 0])
    assert report[7] == 0b01
    assert report[-4:] == bytes([0x45, 0x23, 2, 0b10])


def test_landscape_puts_the_phone_top_to_the_right() -> None:
    # Phone's top edge (raw y = 0) lands on the pad's right edge.
    assert SURFACE.turn(0, 0) == (2340, 0)
    assert SURFACE.turn(1080, 2340) == (0, 1080)


def test_pad_buttons_follow_the_volume_keys() -> None:
    pad = t.Pad(t.Mode.PTP, SURFACE, [t.Contact()])
    pad.key(t.KEY_VOLUMEDOWN, 1)
    pad.key(t.KEY_VOLUMEUP, 1)
    assert pad.buttons == 0b11
    pad.key(t.KEY_VOLUMEDOWN, 2)
    pad.key(t.KEY_VOLUMEDOWN, 0)
    assert pad.buttons == 0b10
    apple = t.Pad(t.Mode.APPLE, SURFACE, [t.Contact()])
    apple.key(t.KEY_VOLUMEUP, 1)
    assert apple.buttons == 1
