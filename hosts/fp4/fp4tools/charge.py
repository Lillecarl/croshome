"""Run one charge cycle on the FP4 for a battery test, and put the phone back.

1. Unlock the desk.
2. Keep the screens on (``domicile inhibit-idle`` in a capped user unit) and
   the backlight at full,
   so the battery drains fast.
3. Ask plugd to discharge down to a rest-voltage floor.
4. Wait until plugd charges again (``--until charging``), or until it has
   charged and stopped at the charge limit (``--until held``).
5. Always, also on Ctrl-C, an error or the timeout: stop a discharge that
   is still on, restore the backlight, end the screen hold.

The result: one JSON object with the readings at the start, at the resume
and at the end; one line per plugd change on stderr. It fails when the
phone does not unlock, gets too hot or does not reach the end before the
timeout.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Final, Literal

import anyio

from .desk import DOMICILE, Desk, as_desk
from .touch import HOT, SKIN
from .unlock import unlock

if TYPE_CHECKING:
    from .link import Phone

PLUGD: Final = (
    "dev.lillecarl.plugd.Power /dev/lillecarl/plugd/power dev.lillecarl.plugd.Power1"
)
BACKLIGHT: Final = "/sys/class/backlight/backlight"
HOLD: Final = "charge-cycle-screens"
#: 4.07 V rest voltage is about 75 %, the limit's resume point (measured 2026-12-28).
FLOOR: Final = 4.07
#: Where a cycle ends: plugd charging again, or stopped at the charge limit after it.
type Until = Literal["charging", "held"]


@dataclass(frozen=True, slots=True)
class Reading:
    at: float
    percent: float | None
    state: str
    charger: bool
    floor: float
    skin_c: float


async def read(phone: Phone) -> Reading:
    out = await phone.text(
        f"busctl get-property {PLUGD} Percentage State ChargerOnline DischargeFloor; cat {SKIN}"
    )
    # busctl prints "d 80.8", 's "charging"', "b true", "d 4.07", then the skin in m°C.
    percent, state, charger, floor, skin = (
        line.split(" ", 1)[-1] for line in out.splitlines()
    )
    return Reading(
        at=round(time.monotonic(), 1),
        percent=None if float(percent) < 0 else float(percent),
        state=state.strip('"'),
        charger=charger == "true",
        floor=float(floor),
        skin_c=int(skin) / 1000,
    )


def done(reading: Reading, until: Until, resumed: bool) -> bool:
    if until == "charging":
        return reading.state == "charging"
    return resumed and reading.charger and reading.state == "not-charging"


async def hold_screens(phone: Phone, seconds: float) -> None:
    """Keep the screens on in a transient user unit, capped at ``seconds``.

    A unit, not a child of this run: a hangup does not pass through su, so a
    child kept the hold after the run ended (measured 2026-12-28).
    """
    await release_screens(phone)
    await phone.run(
        as_desk(
            Desk.USER,
            f"systemd-run --user --quiet --unit={HOLD} -p RuntimeMaxSec={int(seconds)} "
            f"-E DOMICILE_SOCK=$DOMICILE_SOCK {DOMICILE} inhibit-idle -- sleep infinity",
        )
    )


async def release_screens(phone: Phone) -> None:
    await phone.run(as_desk(Desk.USER, f"systemctl --user stop {HOLD}"), check=False)


async def cycle(
    phone: Phone,
    *,
    floor: float = FLOOR,
    until: Until = "charging",
    within: float = 3 * 3600.0,
    pin: str,
) -> tuple[int, dict[str, object]]:
    unlocked = await unlock(phone, pin)
    if unlocked["locked"] is not False:
        return 1, {"error": "the desk did not unlock", "unlock": unlocked}
    backlight = int(await phone.text(f"cat {BACKLIGHT}/brightness"))
    readings: dict[str, object] = {"backlight": backlight}
    code = 1
    try:
        await hold_screens(phone, within + 60)
        maximum = await phone.text(f"cat {BACKLIGHT}/max_brightness")
        await phone.run(f"echo {maximum.strip()} > {BACKLIGHT}/brightness")
        readings["start"] = asdict(await read(phone))
        await phone.run(f"busctl call {PLUGD} Discharge d {floor}")
        code, end = await follow(phone, until, within)
        readings |= end
    finally:
        with anyio.CancelScope(shield=True):
            last = await read(phone)
            if last.floor > 0:
                await phone.run(f"busctl call {PLUGD} StopDischarge", check=False)
            await phone.run(f"echo {backlight} > {BACKLIGHT}/brightness", check=False)
            await release_screens(phone)
    return code, readings


async def follow(
    phone: Phone, until: Until, within: float
) -> tuple[int, dict[str, object]]:
    resumed: Reading | None = None
    last: Reading | None = None
    with anyio.move_on_after(within) as timer:
        async with phone.stream(
            "gdbus monitor --system --dest dev.lillecarl.plugd.Power --object-path /dev/lillecarl/plugd/power"
        ) as changes:
            async for _ in changes:
                reading = await read(phone)
                if last is not None and replace(reading, at=last.at) == last:
                    continue
                last = reading
                print(json.dumps(asdict(reading)), file=sys.stderr)
                if reading.skin_c >= HOT - 3:
                    return 1, {
                        "error": f"skin {reading.skin_c} °C",
                        "end": asdict(reading),
                    }
                if resumed is None and reading.state == "charging":
                    resumed = reading
                if done(reading, until, resumed is not None):
                    return 0, {
                        "resumed": asdict(resumed) if resumed else None,
                        "end": asdict(reading),
                    }
    if timer.cancelled_caught:
        return 1, {
            "error": "timeout",
            "resumed": asdict(resumed) if resumed else None,
            "end": asdict(last) if last else None,
        }
    return 1, {
        "error": "plugd's change stream ended",
        "end": asdict(last) if last else None,
    }
