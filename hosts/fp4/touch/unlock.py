#!/usr/bin/env agent-python
"""Unlock the FP4: log in at the greeter, or unlock the desk's lock screen.

Typing is refused on both, so the digits go in as real touches on
/dev/input/event3. Each screen has its own keypad, in CSS px on the 432x936
desk (panel = CSS x 2.5):

- lock screen: Lock.svelte's PIN pad, columns 132/216/300, rows 424..676.
- greeter: the same PIN pad, lower down: columns 132/216/300, rows
  464..716. Measured from a screenshot of the Svelte greeter, 2026-12-17.

Both submit on the fourth digit (pinLength 4). Usage: unlock.py [PIN]
[--force] (default 1234). Exit 3 while a person uses the phone, unless
--force (guard.py). Prints {"screen": ..., "locked": ...} as JSON; exit 1 if the
desk is still locked or no session came up. adb or SSH as in link.py.
"""

from __future__ import annotations

import json
import sys

import anyio

from guard import IN_USE_EXIT, InUse, step_aside
from link import Phone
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

GREETER_ROWS = (464, 548, 632, 716)


async def desk_status(phone: Phone, desk: str) -> dict[str, bool] | None:
    """The desk's status, or None when no desk answers there."""
    result = await phone.run(desk.format("status --json"), check=False)
    # adb reports success with empty output when su's command fails.
    if result.returncode != 0 or not result.text.lstrip().startswith("{"):
        return None
    full = json.loads(result.stdout)["status"]
    return {"locked": full["locked"], "screens_off": full["screens_off"]}


def pad_position(key: str, rows: tuple[int, ...]) -> tuple[float, float]:
    index = LOCK_PAD.index(key)
    return LOCK_COLUMNS[index % 3], rows[index // 3]


async def type_pin(
    phone: Phone, pin: str, positions: list[tuple[float, float]]
) -> None:
    for n, (x, y) in enumerate(positions):
        down, up = tap(round(x * SCALE), round(y * SCALE), 100 + n)
        await phone.push(down, f"/tmp/pin{n}-down.bin")
        await phone.push(up, f"/tmp/pin{n}-up.bin")
    await phone.run(
        "; ".join(
            f"cat /tmp/pin{n}-down.bin > {TOUCH}; sleep 0.08; cat /tmp/pin{n}-up.bin > {TOUCH}; sleep 0.3"
            for n in range(len(pin))
        )
    )


async def unlock(phone: Phone, pin: str) -> dict[str, str | bool | None]:
    """Unlock whichever screen shows; ``locked`` is False on success."""
    user = await desk_status(phone, USER_DESK)
    if user is None:
        if await desk_status(phone, GREETER_DESK) is None:
            return {"screen": "none", "locked": None}
        await phone.run(GREETER_DESK.format("wake-displays"), check=False)
        await anyio.sleep(0.8)
        await type_pin(phone, pin, [pad_position(d, GREETER_ROWS) for d in pin])
        # The session takes a few seconds to come up after the greeter.
        for _ in range(20):
            await anyio.sleep(1)
            user = await desk_status(phone, USER_DESK)
            if user is not None:
                break
        return {"screen": "greeter", **(user or {"locked": None})}
    if not user["locked"]:
        return {"screen": "desk", **user}
    await phone.run(USER_DESK.format("wake-displays"))
    await anyio.sleep(0.8)
    await type_pin(phone, pin, [pad_position(d, LOCK_ROWS) for d in pin])
    await anyio.sleep(2)
    return {
        "screen": "lock",
        **(await desk_status(phone, USER_DESK) or {"locked": True}),
    }


async def main(pin: str, force: bool) -> int:
    async with Phone() as phone:
        if not force:
            try:
                await step_aside(phone)
            except InUse as used:
                sys.stderr.write(f"unlock.py: {used}\n")
                return IN_USE_EXIT
        result = await unlock(phone, pin)
    print(json.dumps(result))
    return 0 if result["locked"] is False else 1


if __name__ == "__main__":
    args = [arg for arg in sys.argv[1:] if arg != "--force"]
    sys.exit(anyio.run(main, args[0] if args else "1234", "--force" in sys.argv[1:]))
