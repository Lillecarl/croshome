#!/usr/bin/env agent-python
"""Drive the FP4 desk with real touches. Coordinates are CSS px (panel = CSS x 2.5).

phone.py shot NAME              screenshot to NAME.png
phone.py tap X Y [NAME]         tap, then screenshot if NAME
phone.py swipe X1 Y1 X2 Y2 [NAME] [--steps N] [--hold S]
phone.py press X Y SECONDS [NAME]   long press
phone.py key power|up|down [NAME] [--hold S]   press a hardware key
phone.py domicile ARGS...       run the domicile CLI as the desk user

Input commands step aside while a person uses the phone (guard.py): exit 3,
unless --force comes before the command.

adb over USB by default; PHONE_SSH and PHONE_SSH_JUMP select SSH (see link.py).
"""

from __future__ import annotations

import argparse
import random
import sys

import anyio

from guard import IN_USE_EXIT, InUse, step_aside
from link import Phone
from tap import EV_ABS, EV_KEY, EV_SYN, POS_X, POS_Y, event, tap

SCALE = 2.5
#: Commands that put input in, and so step aside while a person uses the phone.
INPUT = frozenset({"tap", "press", "swipe", "key", "chord"})
TOUCH = "/dev/input/event3"
# Each key has its own device: a write there reaches every reader of it.
KEYS = {
    "power": ("/dev/input/event0", 116),
    "up": ("/dev/input/event4", 115),
    "down": ("/dev/input/event1", 114),
}
# sdm-skin-thermal: the device tree (mobile-nixos patch 0041) throttles the big
# cores at 80 °C and powers off at 85 °C. Stop just short of the power-off.
SKIN = "/sys/class/thermal/thermal_zone37/temp"
HOT = 83.0
DESK = (
    "su lillecarl -c 'export XDG_RUNTIME_DIR=/run/user/1000 "
    "DOMICILE_SOCK=$(ls -t /run/user/1000/domicile-ipc.*.sock | head -1); domicile {}'"
)


async def wake(phone: Phone) -> None:
    """Light blanked screens first: the desk swallows the touch that wakes them (Lillecarl/domicile#66)."""
    await phone.run(DESK.format("wake-displays"))


def panel(value: float) -> int:
    return round(value * SCALE)


async def play(
    phone: Phone,
    chunks: list[bytes],
    delays: list[float],
    device: str | list[str] = TOUCH,
) -> None:
    """Push each chunk and write them to DEVICE, or each to its own, with a delay after each."""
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


async def shot(phone: Phone, name: str | None, settle: float = 1.0) -> None:
    if not name:
        return
    await anyio.sleep(settle)
    # The compositor never answers a screenshot while the screens are dark.
    await wake(phone)
    # domicile refuses a screenshot while locked; a leftover file would pass
    # for a fresh one.
    said = await phone.text(
        "rm -f /tmp/s.png; " + DESK.format("screenshot /tmp/s.png") + " 2>&1",
        check=False,
    )
    if (await phone.text("test -s /tmp/s.png && echo ok", check=False)).strip() != "ok":
        sys.stderr.write(f"phone.py: no screenshot: {said.strip()}\n")
        return
    await anyio.Path(f"{name}.png").write_bytes(await phone.pull("/tmp/s.png"))
    print(f"{name}.png")


async def gesture(
    phone: Phone, x1: float, y1: float, x2: float, y2: float, steps: int, hold: float
) -> None:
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
        delays.append(0.016)
    chunks.append(up)
    delays.append(0)
    await play(phone, chunks, delays)


def parse() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--force", action="store_true", help="act even while a person uses the phone"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("shot")
    p.add_argument("name")
    p = sub.add_parser("tap")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p.add_argument("name", nargs="?")
    p = sub.add_parser("press")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p.add_argument("seconds", type=float)
    p.add_argument("name", nargs="?")
    p = sub.add_parser("swipe")
    for coord in ("x1", "y1", "x2", "y2"):
        p.add_argument(coord, type=float)
    p.add_argument("name", nargs="?")
    p.add_argument("--steps", type=int, default=12)
    p.add_argument("--hold", type=float, default=0.03)
    p = sub.add_parser("key")
    p.add_argument("key", choices=KEYS)
    p.add_argument("name", nargs="?")
    p.add_argument("--hold", type=float, default=0.1)
    # Two keys held together, as a person presses Volume Down and Power: one
    # command, so the gap between them is the one asked for.
    p = sub.add_parser("chord")
    p.add_argument("first", choices=KEYS)
    p.add_argument("second", choices=KEYS)
    p.add_argument("name", nargs="?")
    p.add_argument("--gap", type=float, default=0.05)
    p.add_argument("--hold", type=float, default=0.2)
    p = sub.add_parser("domicile")
    p.add_argument("args", nargs=argparse.REMAINDER)
    return parser.parse_args()


async def main(args: argparse.Namespace) -> int:
    async with Phone() as phone:
        skin = int((await phone.text(f"cat {SKIN}")).strip()) / 1000
        if skin > HOT and args.cmd != "domicile":
            sys.stderr.write(
                f"phone.py: skin at {skin:.1f} °C, over {HOT}: let it cool\n"
            )
            return 2

        if args.cmd in INPUT and not args.force:
            try:
                await step_aside(phone)
            except InUse as used:
                sys.stderr.write(f"phone.py: {used}\n")
                return IN_USE_EXIT

        if args.cmd in ("tap", "press", "swipe"):
            await wake(phone)

        match args.cmd:
            case "shot":
                await shot(phone, args.name, 0)
            case "tap":
                down, up = tap(panel(args.x), panel(args.y), random.randint(1, 60000))
                await play(phone, [down, up], [0.08, 0])
                await shot(phone, args.name)
            case "press":
                down, up = tap(panel(args.x), panel(args.y), random.randint(1, 60000))
                await play(phone, [down, up], [args.seconds, 0])
                await shot(phone, args.name)
            case "swipe":
                await gesture(
                    phone, args.x1, args.y1, args.x2, args.y2, args.steps, args.hold
                )
                await shot(phone, args.name)
            case "key":
                device, code = KEYS[args.key]
                down = event(EV_KEY, code, 1) + event(EV_SYN, 0, 0)
                up = event(EV_KEY, code, 0) + event(EV_SYN, 0, 0)
                await play(phone, [down, up], [args.hold, 0], device)
                await shot(phone, args.name)
            case "chord":
                (first, one), (second, two) = KEYS[args.first], KEYS[args.second]
                chunks = [
                    event(EV_KEY, one, 1) + event(EV_SYN, 0, 0),
                    event(EV_KEY, two, 1) + event(EV_SYN, 0, 0),
                    event(EV_KEY, two, 0) + event(EV_SYN, 0, 0),
                    event(EV_KEY, one, 0) + event(EV_SYN, 0, 0),
                ]
                await play(
                    phone,
                    chunks,
                    [args.gap, args.hold, 0, 0],
                    [first, second, second, first],
                )
                await shot(phone, args.name)
            case "domicile":
                sys.stdout.write(await phone.text(DESK.format(" ".join(args.args))))
    return 0


if __name__ == "__main__":
    sys.exit(anyio.run(main, parse()))
