"""Battery guards: a lower charge current when hot, and a drain above a voltage ceiling."""

from __future__ import annotations

from enum import StrEnum

from plugd_power.limit import Behaviour


def heat_level(temp_dc: int | None, thresholds: tuple[int, ...], hysteresis_dc: int, level: int) -> int:
    """How many of *thresholds* (ascending, tenths of °C) *temp_dc* has reached.

    A level rises at its threshold and falls only *hysteresis_dc* below it, so
    the charge current does not toggle at the edge. An unknown temperature
    keeps the level.
    """
    if temp_dc is None:
        return level
    reached = sum(temp_dc >= threshold for threshold in thresholds)
    while level > reached and temp_dc <= thresholds[level - 1] - hysteresis_dc:
        level -= 1
    return max(level, reached)


class Ceiling(StrEnum):
    CLEAR = "clear"
    #: Above the ceiling: run from the battery to bring its voltage down.
    DRAIN = "drain"
    #: Drained below the ceiling: the battery rests until well below it.
    REST = "rest"


def ceiling_step(voltage_uv: int | None, ceiling_uv: int, hysteresis_uv: int, state: Ceiling) -> Ceiling:
    """The next ceiling state for a battery at *voltage_uv*.

    A drain ends *hysteresis_uv* below the ceiling. The battery then rests,
    not charges, until it is two hysteresis bands below: a drained cell
    reads low under load and recovers at rest, and charging at once would
    swing it back over the ceiling.
    """
    if voltage_uv is None or ceiling_uv <= 0:
        return state if ceiling_uv > 0 else Ceiling.CLEAR
    if voltage_uv > ceiling_uv:
        return Ceiling.DRAIN
    if state is Ceiling.DRAIN:
        return Ceiling.REST if voltage_uv <= ceiling_uv - hysteresis_uv else Ceiling.DRAIN
    if state is Ceiling.REST:
        return Ceiling.CLEAR if voltage_uv <= ceiling_uv - 2 * hysteresis_uv else Ceiling.REST
    return Ceiling.CLEAR


CEILING_BEHAVIOUR: dict[Ceiling, Behaviour] = {
    Ceiling.DRAIN: Behaviour.FORCE_DISCHARGE,
    Ceiling.REST: Behaviour.INHIBIT_CHARGE,
}
