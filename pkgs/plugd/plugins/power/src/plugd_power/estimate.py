"""The battery's charge from its rest voltage and an OCV table.

Some gauges report a percentage that is only the terminal voltage on a
straight line: the FP4's ``qcom_qg`` reads 58 % on battery and 70 % a few
minutes into charging. The rest voltage takes the current's drop across
the battery's resistance out, and the cell's own OCV table turns it into
charge.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib.resources import files

import anyio


@dataclass(frozen=True, slots=True)
class Profile:
    #: The table's columns, in tenths of a degree Celsius, ascending.
    temps_dc: tuple[int, ...]
    #: ``(percent, OCV in µV per column)``, from full to empty.
    rows: tuple[tuple[float, tuple[int, ...]], ...]


def parse_profile(text: str) -> Profile:
    """A profile from its JSON: ``{"temps_dc": [...], "ocv": [[percent, [µV, ...]], ...]}``.

    Raises :exc:`ValueError` for a table whose shape or order is wrong.
    """
    document = json.loads(text)
    temps = tuple(int(t) for t in document["temps_dc"])
    rows = tuple((float(percent), tuple(int(v) for v in ocvs)) for percent, ocvs in document["ocv"])
    if len(temps) < 1 or list(temps) != sorted(temps):
        raise ValueError("temps_dc must be ascending")
    if len(rows) < 2 or any(len(ocvs) != len(temps) for _, ocvs in rows):
        raise ValueError("every OCV row needs one value per temperature")
    for upper, lower in zip(rows, rows[1:], strict=False):
        if upper[0] <= lower[0] or any(u < v for u, v in zip(upper[1], lower[1], strict=True)):
            raise ValueError(f"rows must run from full to empty: {upper[0]} then {lower[0]}")
    return Profile(temps, rows)


async def load_profile(name: str) -> Profile:
    """A profile shipped with this package (``fairphone-fp4``), or one at a path (with a ``/``)."""
    path = name if "/" in name else str(files("plugd_power").joinpath("profiles", f"{name}.json"))
    return parse_profile(await anyio.Path(path).read_text())


def rest_voltage(voltage_uv: int, current_ua: int, resistance_uohm: int) -> int:
    """The voltage with no current: charging (positive) current raises the terminal voltage by I x R."""
    return voltage_uv - current_ua * resistance_uohm // 1_000_000


def _between(low: float, high: float, at: float, low_value: float, high_value: float) -> float:
    if high == low:
        return low_value
    return low_value + (high_value - low_value) * (at - low) / (high - low)


def _column(profile: Profile, temp_dc: int) -> list[float]:
    """Each row's OCV at *temp_dc*, between the two nearest columns; held at the table's ends."""
    temps = profile.temps_dc
    clamped = min(max(temp_dc, temps[0]), temps[-1])
    upper = next(i for i, t in enumerate(temps) if t >= clamped)
    lower = max(upper - 1, 0)
    return [
        _between(temps[lower], temps[upper], clamped, ocvs[lower], ocvs[upper]) if upper else ocvs[0]
        for _, ocvs in profile.rows
    ]


def percentage(profile: Profile, ocv_uv: int, temp_dc: int) -> float:
    """The charge in percent for a rest voltage *ocv_uv* at *temp_dc*, from 0 to 100."""
    ocvs = _column(profile, temp_dc)
    percents = [percent for percent, _ in profile.rows]
    if ocv_uv >= ocvs[0]:
        return percents[0]
    for i in range(1, len(ocvs)):
        if ocv_uv >= ocvs[i]:
            return _between(ocvs[i], ocvs[i - 1], ocv_uv, percents[i], percents[i - 1])
    return percents[-1]
