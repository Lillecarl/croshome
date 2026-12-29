"""Charge put into the battery: the current the gauge reports, summed over time (croshome#35).

Equivalent full cycles follow as this total over the full charge. The stock
gauge's cycle buckets in the PMIC stop changing under mainline, so plugd counts.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from plugd import Stamp

NS_PER_HOUR: Final = 3600 * 10**9

TABLE: Final = """CREATE TABLE IF NOT EXISTS power_charged (
    charged_uah REAL NOT NULL, since_wall_ns INTEGER NOT NULL,
    boot_id TEXT NOT NULL, boottime_ns INTEGER NOT NULL, current_ua INTEGER)"""
SELECT: Final = "SELECT charged_uah, since_wall_ns, boot_id, boottime_ns, current_ua FROM power_charged"


@dataclass(frozen=True, slots=True)
class Charged:
    charged_uah: float
    since_wall_ns: int
    #: The last sample counted: the next one adds the charge between the two.
    boot_id: str
    boottime_ns: int
    current_ua: int | None


def count(charged: Charged | None, when: Stamp, current_ua: int | None, max_gap_ns: int) -> Charged:
    """*charged* with the sample at *when* added.

    Each pair of samples adds the trapezoid of the positive current between
    them. A pair across a boot, or further apart than *max_gap_ns*, adds
    nothing: the current between them is unknown.
    """
    if charged is None:
        return Charged(0.0, when.wall_ns, when.boot_id, when.boottime_ns, current_ua)
    gap = when.boottime_ns - charged.boottime_ns
    added = 0.0
    if (
        when.boot_id == charged.boot_id
        and 0 < gap <= max_gap_ns
        and charged.current_ua is not None
        and current_ua is not None
    ):
        added = (max(charged.current_ua, 0) + max(current_ua, 0)) / 2 * gap / NS_PER_HOUR
    return replace(
        charged,
        charged_uah=charged.charged_uah + added,
        boot_id=when.boot_id,
        boottime_ns=when.boottime_ns,
        current_ua=current_ua,
    )


def stored(rows: list[tuple[object, ...]]) -> Charged | None:
    """The count in the table's one row; None when the table is empty or the row unreadable."""
    if not rows:
        return None
    match rows[0]:
        case (float() | int() as uah, int() as since, str() as boot, int() as boottime, int() | None as current):
            return Charged(float(uah), since, boot, boottime, current)
        case _:
            return None


def row(charged: Charged) -> tuple[float, int, str, int, int | None]:
    return (charged.charged_uah, charged.since_wall_ns, charged.boot_id, charged.boottime_ns, charged.current_ua)
