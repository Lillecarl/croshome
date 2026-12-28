"""A USB PD PPS contract, stepped by the battery's charge current.

The SMB5 bucks VBUS down to the battery, so each volt above what the
charger needs is lost as heat. The stepper starts at the highest voltage
and steps down while the battery current holds, then steps back once and
holds there. tcpm does not renew a PPS request by itself, and the source
hard-resets the port after 15 s without one, so every tick writes the
voltage again.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from plugd_power.limit import bracketed

#: tcpm's ``online`` values on its power supply.
FIXED_ONLINE: Final = 1
PPS_ONLINE: Final = 2


@dataclass(frozen=True, slots=True)
class Range:
    min_uv: int
    max_uv: int
    step_uv: int
    #: The fraction of the best battery current a step down may keep and still count as holding.
    tolerance: float


@dataclass(frozen=True, slots=True)
class Seek:
    voltage_uv: int
    best_ua: int
    settled: bool


def seek_step(seek: Seek | None, battery_ua: int, pps: Range) -> Seek:
    """The next PPS voltage, from the battery current measured at *seek*'s voltage."""
    if seek is None:
        return Seek(pps.max_uv, battery_ua, settled=False)
    if seek.settled:
        return seek
    if battery_ua < seek.best_ua * pps.tolerance:
        return Seek(min(seek.voltage_uv + pps.step_uv, pps.max_uv), seek.best_ua, settled=True)
    best = max(seek.best_ua, battery_ua)
    lower = seek.voltage_uv - pps.step_uv
    if lower < pps.min_uv:
        return Seek(seek.voltage_uv, best, settled=True)
    return Seek(lower, best, settled=False)


def pps_offered(usb_type: str) -> bool:
    """Whether tcpm's ``usb_type`` read says the source offers PPS: ``C PD [PD_PPS] ...``."""
    return "PPS" in (bracketed(usb_type) or "")
