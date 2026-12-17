#!/usr/bin/env agent-python
"""Drive the FP4 desk over adb with real touches. Coordinates are CSS px (panel = CSS x 2.5).

phone.py shot NAME              screenshot to NAME.png
phone.py tap X Y [NAME]         tap, then screenshot if NAME
phone.py swipe X1 Y1 X2 Y2 [NAME] [--steps N] [--hold S]
phone.py press X Y SECONDS [NAME]   long press
phone.py key power|up|down [NAME] [--hold S]   press a hardware key
phone.py domicile ARGS...       run the domicile CLI as the desk user
"""

from __future__ import annotations

import argparse
import os
import random
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from tap import EV_ABS, EV_KEY, EV_SYN, POS_X, POS_Y, event, tap

SCALE = 2.5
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


# PHONE_SSH=user@host drives the phone over the network instead of USB; the
# user needs passwordless sudo, because adb shell runs as root.
SSH = os.environ.get("PHONE_SSH")


def remote(command: str) -> list[str]:
    if SSH:
        return [
            "ssh",
            "-o",
            "BatchMode=yes",
            # One connection for every call: a fresh handshake costs ~0.3 s.
            "-o",
            "ControlMaster=auto",
            "-o",
            "ControlPath=/tmp/phone-ssh-%C",
            "-o",
            "ControlPersist=10m",
            SSH,
            "sudo -n sh -c " + shlex.quote(command),
        ]
    return ["adb", "shell", command]


def adb(command: str) -> str:
    return subprocess.run(
        remote(command), check=True, capture_output=True, text=True
    ).stdout


def push(data: bytes, path: str) -> None:
    if SSH:
        subprocess.run(
            remote(f"cat > {path}"), input=data, check=True, capture_output=True
        )
        return
    with tempfile.NamedTemporaryFile() as file:
        file.write(data)
        file.flush()
        subprocess.run(
            ["adb", "push", file.name, path], check=True, capture_output=True
        )


def pull(path: str) -> bytes:
    if SSH:
        return subprocess.run(
            remote(f"cat {path}"), check=True, capture_output=True
        ).stdout
    return subprocess.run(
        ["adb", "exec-out", f"cat {path}"], check=True, capture_output=True
    ).stdout


def wake() -> None:
    """Light blanked screens first: the desk swallows the touch that wakes them (Lillecarl/domicile#66)."""
    adb(DESK.format("wake-displays"))


def panel(value: float) -> int:
    return round(value * SCALE)


def play(
    chunks: list[bytes], delays: list[float], device: str | list[str] = TOUCH
) -> None:
    """Push each chunk and write them to DEVICE, or each to its own, with a delay after each."""
    devices = [device] * len(chunks) if isinstance(device, str) else device
    for n, data in enumerate(chunks):
        push(data, f"/tmp/ev{n}.bin")
    adb(
        "; ".join(
            f"cat /tmp/ev{n}.bin > {devices[n]}; sleep {delays[n]}"
            for n in range(len(chunks))
        )
    )


def shot(name: str | None, settle: float = 1.0) -> None:
    if not name:
        return
    time.sleep(settle)
    # The compositor never answers a screenshot while the screens are dark.
    wake()
    # domicile refuses a screenshot while locked; a leftover file would pass
    # for a fresh one.
    said = adb("rm -f /tmp/s.png; " + DESK.format("screenshot /tmp/s.png") + " 2>&1")
    if adb("test -s /tmp/s.png && echo ok").strip() != "ok":
        sys.stderr.write(f"phone.py: no screenshot: {said.strip()}\n")
        return
    Path(f"{name}.png").write_bytes(pull("/tmp/s.png"))
    print(f"{name}.png")


def gesture(
    x1: float, y1: float, x2: float, y2: float, steps: int, hold: float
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
    play(chunks, delays)


def main() -> int:
    parser = argparse.ArgumentParser()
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
    # adb call, so the gap between them is the one asked for.
    p = sub.add_parser("chord")
    p.add_argument("first", choices=KEYS)
    p.add_argument("second", choices=KEYS)
    p.add_argument("name", nargs="?")
    p.add_argument("--gap", type=float, default=0.05)
    p.add_argument("--hold", type=float, default=0.2)
    p = sub.add_parser("domicile")
    p.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    skin = int(adb(f"cat {SKIN}").strip()) / 1000
    if skin > HOT and args.cmd != "domicile":
        sys.stderr.write(f"phone.py: skin at {skin:.1f} °C, over {HOT}: let it cool\n")
        return 2

    if args.cmd in ("tap", "press", "swipe"):
        wake()

    match args.cmd:
        case "shot":
            shot(args.name, 0)
        case "tap":
            down, up = tap(panel(args.x), panel(args.y), random.randint(1, 60000))
            play([down, up], [0.08, 0])
            shot(args.name)
        case "press":
            down, up = tap(panel(args.x), panel(args.y), random.randint(1, 60000))
            play([down, up], [args.seconds, 0])
            shot(args.name)
        case "swipe":
            gesture(args.x1, args.y1, args.x2, args.y2, args.steps, args.hold)
            shot(args.name)
        case "key":
            device, code = KEYS[args.key]
            down = event(EV_KEY, code, 1) + event(EV_SYN, 0, 0)
            up = event(EV_KEY, code, 0) + event(EV_SYN, 0, 0)
            play([down, up], [args.hold, 0], device)
            shot(args.name)
        case "chord":
            (first, one), (second, two) = KEYS[args.first], KEYS[args.second]
            chunks = [
                event(EV_KEY, one, 1) + event(EV_SYN, 0, 0),
                event(EV_KEY, two, 1) + event(EV_SYN, 0, 0),
                event(EV_KEY, two, 0) + event(EV_SYN, 0, 0),
                event(EV_KEY, one, 0) + event(EV_SYN, 0, 0),
            ]
            play(chunks, [args.gap, args.hold, 0, 0], [first, second, second, first])
            shot(args.name)
        case "domicile":
            sys.stdout.write(adb(DESK.format(" ".join(args.args))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
