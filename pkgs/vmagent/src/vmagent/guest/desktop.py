"""The user's desktop: capture it, and click and type into it. Windows only.

Runs in the user instance, which lives in the logged-in session: a process
in session 0 sees only an empty desktop.
"""

from __future__ import annotations

import ctypes
import struct
import sys
from ctypes import wintypes
from pathlib import Path
from typing import TYPE_CHECKING, Final

from vmagent.protocol import RemoteError

if TYPE_CHECKING:
    from vmagent.protocol import Json

if sys.platform != "win32":
    msg = "vmagent.guest.desktop runs on Windows only"
    raise ImportError(msg)

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

SM_XVIRTUALSCREEN: Final = 76
SM_YVIRTUALSCREEN: Final = 77
SM_CXVIRTUALSCREEN: Final = 78
SM_CYVIRTUALSCREEN: Final = 79
HALFTONE: Final = 4
SRCCOPY: Final = 0x00CC0020
CAPTUREBLT: Final = 0x40000000
DIB_RGB_COLORS: Final = 0
# Per-monitor v2: real pixels, not the 100%-scaled ones an unaware process gets.
PER_MONITOR_AWARE_V2: Final = ctypes.c_void_p(-4)

INPUT_MOUSE: Final = 0
INPUT_KEYBOARD: Final = 1
MOUSEEVENTF_LEFTDOWN: Final = 0x0002
MOUSEEVENTF_LEFTUP: Final = 0x0004
MOUSEEVENTF_RIGHTDOWN: Final = 0x0008
MOUSEEVENTF_RIGHTUP: Final = 0x0010
KEYEVENTF_KEYUP: Final = 0x0002
KEYEVENTF_UNICODE: Final = 0x0004

# Virtual-key codes by name, for `key`.
KEYS: Final = {
    "esc": 0x1B,
    "enter": 0x0D,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "win": 0x5B,
    "alt": 0x12,
    "ctrl": 0x11,
    "shift": 0x10,
    "grave": 0xC0,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class KEYBDINPUT(ctypes.Structure):
    _fields_ = (
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class _INPUTUNION(ctypes.Union):
    _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT))


class INPUT(ctypes.Structure):
    _fields_ = (("type", wintypes.DWORD), ("u", _INPUTUNION))


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = (
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    )


_aware = False


def _dpi_aware() -> None:
    global _aware  # noqa: PLW0603 — once per process; Windows allows it once
    if not _aware:
        user32.SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)
        _aware = True


def _screen() -> tuple[int, int, int, int]:
    _dpi_aware()
    return (
        user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def capture(path: Path, scale: int) -> Json:
    """The whole desktop, shrunk by `scale`, as a 24-bit BMP at `path`."""
    left, top, width, height = _screen()
    w, h = width // scale, height // scale
    screen = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, w, h)
    try:
        gdi32.SelectObject(mem, bitmap)
        gdi32.SetStretchBltMode(mem, HALFTONE)
        if not gdi32.StretchBlt(
            mem, 0, 0, w, h, screen, left, top, width, height, SRCCOPY | CAPTUREBLT
        ):
            raise RemoteError("Capture", f"StretchBlt failed: {ctypes.get_last_error()}")
        stride = (w * 3 + 3) & ~3
        info = BITMAPINFOHEADER(
            biSize=ctypes.sizeof(BITMAPINFOHEADER),
            biWidth=w,
            biHeight=h,
            biPlanes=1,
            biBitCount=24,
            biSizeImage=stride * h,
        )
        pixels = ctypes.create_string_buffer(stride * h)
        if not gdi32.GetDIBits(
            mem, bitmap, 0, h, pixels, ctypes.byref(info), DIB_RGB_COLORS
        ):
            raise RemoteError("Capture", f"GetDIBits failed: {ctypes.get_last_error()}")
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen)
    offset = 14 + ctypes.sizeof(BITMAPINFOHEADER)
    header = struct.pack("<2sIHHI", b"BM", offset + len(pixels), 0, 0, offset)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + bytes(info) + pixels.raw)
    return {
        "path": str(path),
        "width": w,
        "height": h,
        "screenWidth": width,
        "screenHeight": height,
        "scale": scale,
    }


def _send(inputs: list[INPUT]) -> None:
    array = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise RemoteError("Input", f"SendInput sent {sent} of {len(inputs)}")


def _mouse(flags: int) -> INPUT:
    return INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(dwFlags=flags)))


def _key(vk: int, flags: int = 0, scan: int = 0) -> INPUT:
    return INPUT(
        type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags))
    )


def click(x: int, y: int, *, scale: int = 1, right: bool = False) -> None:
    """At pixel (x, y) of a screenshot taken at `scale`."""
    left, top, _, _ = _screen()
    if not user32.SetCursorPos(left + x * scale, top + y * scale):
        raise RemoteError("Input", f"SetCursorPos failed: {ctypes.get_last_error()}")
    down, up = (
        (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)
        if right
        else (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
    )
    _send([_mouse(down), _mouse(up)])


def press(names: list[str]) -> None:
    """A chord: every key down in order, then up in reverse."""
    try:
        codes = [KEYS[n] for n in names]
    except KeyError as e:
        raise RemoteError("BadParams", f"unknown key {e}; known: {sorted(KEYS)}") from None
    _send(
        [_key(c) for c in codes] + [_key(c, KEYEVENTF_KEYUP) for c in reversed(codes)]
    )


def type_text(text: str) -> None:
    """As Unicode characters, independent of the keyboard layout."""
    events: list[INPUT] = []
    for char in text:
        events += [
            _key(0, KEYEVENTF_UNICODE, ord(char)),
            _key(0, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, ord(char)),
        ]
    _send(events)
