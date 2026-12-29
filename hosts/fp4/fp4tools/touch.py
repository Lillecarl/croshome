"""Real input on the FP4: evdev events written into its device nodes.

Coordinates are CSS px of the 432x936 desk; the panel is CSS x 2.5.
"""

from __future__ import annotations

import random
from typing import TYPE_CHECKING, Final

from .events import EV_ABS, EV_KEY, EV_SYN, POS_X, POS_Y, event, tap

if TYPE_CHECKING:
    from .link import Phone

SCALE: Final = 2.5
TOUCH: Final = "/dev/input/event3"
#: Each key has its own device: a write there reaches every reader of it.
KEYS: Final = {
    "power": ("/dev/input/event0", 116),
    "up": ("/dev/input/event4", 115),
    "down": ("/dev/input/event1", 114),
}
#: sdm-skin-thermal: the device tree (mobile-nixos patch 0041) throttles the big
#: cores at 80 °C and powers off at 85 °C. Input stops just short of the power-off.
SKIN: Final = "/sys/class/thermal/thermal_zone37/temp"
HOT: Final = 83.0
FRAME_SECONDS: Final = 0.016


def panel(value: float) -> int:
    return round(value * SCALE)


async def skin(phone: Phone) -> float:
    """The skin temperature in °C."""
    return int((await phone.text(f"cat {SKIN}")).strip()) / 1000


async def play(
    phone: Phone,
    chunks: list[bytes],
    delays: list[float],
    device: str | list[str] = TOUCH,
) -> None:
    """Write each chunk to ``device``, or each to its own, with a delay after each."""
    devices = [device] * len(chunks) if isinstance(device, str) else device
    for n, data in enumerate(chunks):
        await phone.push(data, f"/tmp/ev{n}.bin")
    # One command for the whole gesture: the delays are the phone's, not the network's.
    await phone.run(
        "; ".join(
            f"cat /tmp/ev{n}.bin > {devices[n]}; sleep {delays[n]}"
            for n in range(len(chunks))
        )
    )


async def press(phone: Phone, x: float, y: float, seconds: float = 0.08) -> None:
    """A finger down at ``x`` ``y`` for ``seconds``: a tap, or a long press."""
    down, up = tap(panel(x), panel(y), random.randint(1, 60000))
    await play(phone, [down, up], [seconds, 0])


async def presses(
    phone: Phone, points: list[tuple[float, float]], gap: float = 0.3
) -> None:
    """Taps one after the other, as on a keypad."""
    chunks: list[bytes] = []
    delays: list[float] = []
    for n, (x, y) in enumerate(points):
        down, up = tap(panel(x), panel(y), 100 + n)
        chunks += [down, up]
        delays += [0.08, gap]
    await play(phone, chunks, delays)


async def swipe(
    phone: Phone,
    start: tuple[float, float],
    end: tuple[float, float],
    steps: int = 12,
    hold: float = 0.03,
) -> None:
    (x1, y1), (x2, y2) = start, end
    down, up = tap(panel(x1), panel(y1), random.randint(1, 60000))
    chunks = [down]
    delays = [hold]
    for i in range(1, steps + 1):
        x = x1 + (x2 - x1) * i / steps
        y = y1 + (y2 - y1) * i / steps
        chunks.append(
            event(EV_ABS, POS_X, panel(x))
            + event(EV_ABS, POS_Y, panel(y))
            + event(EV_SYN, 0, 0)
        )
        delays.append(FRAME_SECONDS)
    chunks.append(up)
    delays.append(0)
    await play(phone, chunks, delays)


def key_event(code: int, down: bool) -> bytes:
    return event(EV_KEY, code, 1 if down else 0) + event(EV_SYN, 0, 0)


async def key(
    phone: Phone, name: str, hold: float = 0.1, times: int = 1, gap: float = 0.1
) -> None:
    """``times`` presses, ``gap`` seconds apart, as a double press of Power: one command, so the gap is the one asked for."""
    device, code = KEYS[name]
    chunks: list[bytes] = []
    delays: list[float] = []
    for _ in range(times):
        chunks += [key_event(code, True), key_event(code, False)]
        delays += [hold, gap]
    await play(phone, chunks, [*delays[:-1], 0], device)


async def chord(
    phone: Phone, first: str, second: str, gap: float = 0.05, hold: float = 0.2
) -> None:
    """Two keys held together, as a person presses Volume Down and Power: one command, so the gap is the one asked for."""
    (one_device, one), (two_device, two) = KEYS[first], KEYS[second]
    chunks = [
        key_event(one, True),
        key_event(two, True),
        key_event(two, False),
        key_event(one, False),
    ]
    await play(
        phone,
        chunks,
        [gap, hold, 0, 0],
        [one_device, two_device, two_device, one_device],
    )
