from __future__ import annotations

import dataclasses
import struct

import touchpad as t

SURFACE = t.Surface(2340, 1080, 145.0, 66.9, True)


def test_touch_fields_name_contact_fields() -> None:
    fields = {f.name for f in dataclasses.fields(t.Contact)}
    assert set(t.TOUCH_FIELDS.values()) == fields


def test_captured_mt2_blobs_have_their_lengths() -> None:
    assert len(t.MT2_TRACKPAD_DESCRIPTOR) == 110
    assert len(t.MT2_ACTUATOR_DESCRIPTOR) == 36
    assert len(t.MT2_PROPERTIES) == 75
    assert len(t.MT2_IDLE_FRAME) == 30


def magicmouse_decode(tdata: bytes) -> tuple[int, int, int, bool]:
    """hid-magicmouse's Magic Trackpad 2 finger decode, in Python."""

    def s32(v: int) -> int:
        v &= 0xFFFFFFFF
        return v - (1 << 32) if v & 0x80000000 else v

    x = s32(tdata[1] << 27 | tdata[0] << 19) >> 19
    y = -(s32(tdata[3] << 30 | tdata[2] << 22 | tdata[1] << 14) >> 19)
    return tdata[8] & 0xF, x, y, (tdata[3] & 0xC0) == 0x80


def macos_decode(tdata: bytes) -> tuple[int, int, int, int]:
    """The reference firmware's finger word: X13, Y13 (up), type3, state3."""
    word = struct.unpack("<I", tdata[:4])[0]

    def s13(v: int) -> int:
        return v - (1 << 13) if v & 0x1000 else v

    return s13(word & 0x1FFF), s13(word >> 13 & 0x1FFF), word >> 26 & 7, word >> 29


def test_mt2_finger_decodes_for_linux_and_macos() -> None:
    for x, y in [(0, 0), (2340, 1080), (1170, 540)]:
        ax, ay = t.apple_point(SURFACE, x, y)
        assert t.APPLE_X[0] <= ax <= t.APPLE_X[1]
        assert t.APPLE_Y[0] <= ay <= t.APPLE_Y[1]
        active = t.mt2_finger(t.Mt2Finger(ax, -ay, t.TouchState.ACTIVE, 3))
        assert magicmouse_decode(active) == (3, ax, ay, True)
        assert macos_decode(active) == (ax, -ay, 2, 4)
        assert active[4:] == bytes.fromhex("665817") + bytes(
            [t.MT2_LIGHT_PRESSURE, 0x83]
        )
    for state in (t.TouchState.START, t.TouchState.STOP):
        finger = t.mt2_finger(t.Mt2Finger(0, 0, state, 1))
        assert not magicmouse_decode(finger)[3]


def test_mt2_frame_header() -> None:
    finger = t.Mt2Finger(10, 20, t.TouchState.ACTIVE, 0)
    frame = t.mt2_frame(bytes.fromhex("341288"), True, [finger])
    assert frame[:12] == bytes.fromhex("02 01 00 00 00 00 00 03 31 34 12 88")
    assert len(frame) == 12 + 9
    assert t.mt2_frame(bytes(3), False, [])[7] == 2
    stopped = dataclasses.replace(finger, state=t.TouchState.STOP)
    assert t.mt2_frame(bytes(3), False, [stopped])[7] == 2
    assert (
        len(t.mt2_frame(bytes(3), False, [finger] * t.MAX_FINGERS)) <= t.REPORT_LENGTH
    )
    idle = t.mt2_idle_frame(b"\x01\x02\x03")
    assert idle[9:12] == b"\x01\x02\x03" and len(idle) == 30


def test_mt2_timestamp_counts_milliseconds_from_bit_3() -> None:
    assert t.mt2_timestamp(1_000_000) == (8 | 4).to_bytes(3, "little")
    assert t.mt2_timestamp((1 << 21) * 1_000_000 + 2_000_000) == (16 | 4).to_bytes(
        3, "little"
    )


def test_lift_tail_follows_the_reference() -> None:
    stopped = [t.Mt2Finger(1, 2, t.TouchState.STOP, 0)]
    tail = t.lift_tail(100.0, stopped)
    assert tail[0] == (100.010, stopped)
    assert tail[1][1][0].state is t.TouchState.CLEARED and tail[1][1][0].kind == 0
    assert all(fingers == [] for _, fingers in tail[2:])
    assert len(tail) == 33
    assert abs(tail[-1][0] - 100.26) < 1e-9
    assert [due for due, _ in tail] == sorted(due for due, _ in tail)


def test_pad_states_start_active_stop() -> None:
    pad = t.Pad(t.Mode.APPLE, SURFACE, [t.Contact(tracking=1, x=5, y=5)])
    assert pad.mt2_fingers(set())[0].state is t.TouchState.START
    pad.reported = {0}
    assert pad.mt2_fingers(set())[0].state is t.TouchState.ACTIVE
    pad.slots[0].tracking = -1
    assert pad.mt2_fingers({0})[0].state is t.TouchState.STOP
    assert pad.mt2_fingers(set()) == []
    # The same slot touching again is a new touch with the next id.
    pad.slots[0].tracking = 2
    pad.reported = set()
    assert pad.mt2_fingers(set())[0].ident == 2


def feature(
    request_type: int, request: int, rid: int, interface: int, length: int
) -> t.Setup:
    return t.Setup(
        request_type, request, t.HID_FEATURE_REPORT << 8 | rid, interface, length
    )


def test_handshake_selects_and_reads_the_property_blob() -> None:
    features = t.AppleFeatures()
    get01 = feature(0xA1, t.HID_GET_REPORT, 0x01, 0, 64)
    assert t.control_in(features, get01) == bytes.fromhex("01 99 00 02 00")
    t.control_out(features, feature(0x21, t.HID_SET_REPORT, 0x01, 0, 2), b"\x01\xdb")
    assert t.control_in(features, get01) == bytes.fromhex("01 db 00 4b 00")
    blob = t.control_in(features, feature(0xA1, t.HID_GET_REPORT, 0xDB, 0, 255))
    assert blob == b"\xdb" + t.MT2_PROPERTIES
    assert (
        t.control_in(features, feature(0xA1, t.HID_GET_REPORT, 0x00, 0, 8)) == b"\x01"
    )


def test_linux_multitouch_enable_reaches_the_feature() -> None:
    features = t.AppleFeatures()
    # hid-magicmouse sends { 0x02, 0x01 } as feature report 2.
    t.control_out(features, feature(0x21, t.HID_SET_REPORT, 0x02, 0, 2), b"\x02\x01")
    assert features.multitouch
    get02 = feature(0xA1, t.HID_GET_REPORT, 0x02, 0, 8)
    assert t.control_in(features, get02) == b"\x02\x01"


def test_actuator_features_echo_and_unknown_ones_stall() -> None:
    features = t.AppleFeatures()
    get21 = feature(0xA1, t.HID_GET_REPORT, 0x21, 1, 64)
    assert t.control_in(features, get21) is None
    t.control_out(
        features, feature(0x21, t.HID_SET_REPORT, 0x21, 1, 3), b"\x21\x05\x06"
    )
    assert t.control_in(features, get21) == b"\x21\x05\x06"
    assert t.control_in(features, feature(0xA1, t.HID_GET_REPORT, 0xD1, 0, 8)) is None


def test_report_descriptor_per_interface() -> None:
    features = t.AppleFeatures()
    for interface, descriptor in enumerate(t.MT2_REPORT_DESCRIPTORS):
        setup = t.Setup(
            0x81, t.USB_REQ_GET_DESCRIPTOR, t.HID_DT_REPORT << 8, interface, 512
        )
        assert t.control_in(features, setup) == descriptor
    stray = t.Setup(0x81, t.USB_REQ_GET_DESCRIPTOR, t.HID_DT_REPORT << 8, 2, 512)
    assert t.control_in(features, stray) is None


def test_ffs_blobs_are_consistent() -> None:
    blob = t.ffs_descriptors()
    magic, length, flags, fs, hs, ss = struct.unpack_from("<6I", blob)
    assert (magic, length, flags) == (3, len(blob), 1 | 2 | 4 | 64)
    assert (fs, hs, ss) == (7, 7, 10)
    # Walk the descriptors: each one's bLength must land on the next.
    offset, seen = 24, 0
    while offset < len(blob):
        offset += blob[offset]
        seen += 1
    assert (offset, seen) == (len(blob), fs + hs + ss)
    strings = t.ffs_strings()
    assert struct.unpack_from("<4I", strings) == (2, len(strings), 2, 1)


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


def finger_at(state: t.TouchState, x: int = 0, ident: int = 1) -> t.Mt2Finger:
    return t.Mt2Finger(x, 0, state, ident)


def test_a_short_still_touch_is_a_tap() -> None:
    watch = t.TapWatch()
    assert watch.see([finger_at(t.TouchState.START)], 0.0) == 0
    assert watch.see([finger_at(t.TouchState.ACTIVE, 20)], 0.05) == 0
    assert watch.see([finger_at(t.TouchState.STOP, 20)], 0.1) == 1


def test_two_finger_tap_counts_both() -> None:
    watch = t.TapWatch()
    two = [finger_at(t.TouchState.START), finger_at(t.TouchState.START, 500, 2)]
    watch.see(two, 0.0)
    stopped = [dataclasses.replace(f, state=t.TouchState.STOP) for f in two]
    assert watch.see(stopped, 0.1) == 2


def test_long_or_moving_touches_are_not_taps() -> None:
    slow = t.TapWatch()
    slow.see([finger_at(t.TouchState.START)], 0.0)
    assert slow.see([finger_at(t.TouchState.STOP)], 0.3) == 0
    moving = t.TapWatch()
    moving.see([finger_at(t.TouchState.START)], 0.0)
    moving.see([finger_at(t.TouchState.ACTIVE, 200)], 0.05)
    assert moving.see([finger_at(t.TouchState.STOP, 200)], 0.1) == 0
    # The watch starts over after each touch.
    moving.see([finger_at(t.TouchState.START)], 1.0)
    assert moving.see([finger_at(t.TouchState.STOP)], 1.1) == 1


def test_click_tail_presses_then_lifts() -> None:
    stopped = [finger_at(t.TouchState.STOP)]
    frames = t.click_tail(10.0, stopped)
    pressed = [f for _, f, button in frames if button]
    assert len(pressed) == 3
    assert all(f[0].pressure == t.MT2_CLICK_PRESSURE for f in pressed)
    assert all(f[0].state is t.TouchState.ACTIVE for f in pressed)
    assert frames[3][2] is False and frames[4][1] == stopped
    assert [due for due, _, _ in frames] == sorted(due for due, _, _ in frames)
