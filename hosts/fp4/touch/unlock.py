#!/usr/bin/env agent-python
"""Unlock the FP4: log in at the greeter, or unlock the desk's lock screen.

Typing is refused on both, so the digits go in as real touches on
/dev/input/event3. Each screen has its own keypad, in CSS px on the 432x936
desk (panel = CSS x 2.5):

- lock screen: Lock.svelte's PIN pad, columns 132/216/300, rows 424..676.
- greeter: the on-screen keyboard's number layout across the full width,
  columns 73/216/358, rows 660/721/781, "0" at 188,841. Measured from a
  screenshot, 2026-12-08.

Both submit on the fourth digit (pinLength 4). Usage: unlock.py [PIN]
(default 1234). Prints {"screen": ..., "locked": ...} as JSON; exit 1 if the
desk is still locked or no session came up.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from tap import tap

SCALE = 2.5
TOUCH = "/dev/input/event3"
USER_DESK = (
    "su lillecarl -c 'export XDG_RUNTIME_DIR=/run/user/1000 "
    "DOMICILE_SOCK=$(ls -t /run/user/1000/domicile-ipc.*.sock 2>/dev/null | head -1); domicile {}'"
)
GREETER_DESK = (
    "su greeter -s /bin/sh -c 'export XDG_RUNTIME_DIR=/run/user/991 "
    "DOMICILE_SOCK=$(ls -t /run/user/991/domicile-ipc.*.sock 2>/dev/null | head -1); "
    "/run/current-system/sw/bin/domicile {}'"
)

LOCK_COLUMNS = (132, 216, 300)
LOCK_ROWS = (424, 508, 592, 676)
LOCK_PAD = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "erase", "0", "enter")

GREETER_KEYS = {
    **{
        str(1 + row * 3 + column): (x, y)
        for row, y in enumerate((660, 721, 781))
        for column, x in enumerate((73, 216, 358))
    },
    "0": (188, 841),
}


def adb(command: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["adb", "shell", command], check=check, capture_output=True, text=True
    )


def desk_status(desk: str) -> dict[str, bool] | None:
    """The desk's status, or None when no desk answers there."""
    result = adb(desk.format("status --json"), check=False)
    # adb reports success with empty output when su's command fails.
    if result.returncode != 0 or not result.stdout.lstrip().startswith("{"):
        return None
    full = json.loads(result.stdout)["status"]
    return {"locked": full["locked"], "screens_off": full["screens_off"]}


def lock_position(key: str) -> tuple[float, float]:
    index = LOCK_PAD.index(key)
    return LOCK_COLUMNS[index % 3], LOCK_ROWS[index // 3]


def type_pin(pin: str, positions: list[tuple[float, float]]) -> None:
    with tempfile.TemporaryDirectory() as scratch:
        files = []
        for n, (x, y) in enumerate(positions):
            down, up = tap(round(x * SCALE), round(y * SCALE), 100 + n)
            for kind, data in (("down", down), ("up", up)):
                path = Path(scratch) / f"pin{n}-{kind}.bin"
                path.write_bytes(data)
                files.append(str(path))
        subprocess.run(
            ["adb", "push", *files, "/tmp/"], check=True, capture_output=True
        )
    adb(
        "; ".join(
            f"cat /tmp/pin{n}-down.bin > {TOUCH}; sleep 0.08; cat /tmp/pin{n}-up.bin > {TOUCH}; sleep 0.3"
            for n in range(len(pin))
        )
    )


def main() -> int:
    pin = sys.argv[1] if len(sys.argv) > 1 else "1234"
    user = desk_status(USER_DESK)
    if user is None:
        if desk_status(GREETER_DESK) is None:
            print(json.dumps({"screen": "none", "locked": None}))
            return 1
        adb(GREETER_DESK.format("wake-displays"), check=False)
        time.sleep(0.8)
        type_pin(pin, [GREETER_KEYS[digit] for digit in pin])
        # The session takes a few seconds to come up after the greeter.
        for _ in range(20):
            time.sleep(1)
            user = desk_status(USER_DESK)
            if user is not None:
                break
        print(json.dumps({"screen": "greeter", **(user or {"locked": None})}))
        return 0 if user is not None and not user["locked"] else 1
    if not user["locked"]:
        print(json.dumps({"screen": "desk", **user}))
        return 0
    adb(USER_DESK.format("wake-displays"))
    time.sleep(0.8)
    type_pin(pin, [lock_position(digit) for digit in pin])
    time.sleep(2)
    after = desk_status(USER_DESK) or {"locked": True}
    print(json.dumps({"screen": "lock", **after}))
    return 1 if after["locked"] else 0


if __name__ == "__main__":
    sys.exit(main())
