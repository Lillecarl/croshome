"""Power supplies as the kernel reports them, and what the phone is doing with them."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from plugd_power.estimate import Profile, percentage, rest_voltage

if TYPE_CHECKING:
    from collections.abc import Mapping

    import anyio

#: Attributes worth reading; a supply has some of them. Units are the
#: power_supply ABI's: µV, µA, µAh, tenths of a degree Celsius.
ATTRIBUTES: Final = (
    "type",
    "status",
    "online",
    "capacity",
    "voltage_now",
    "voltage_avg",
    "voltage_ocv",
    "current_now",
    "current_avg",
    "temp",
    "usb_type",
    "constant_charge_current",
    "charge_behaviour",
    "charge_full",
    "charge_now",
)


class State(StrEnum):
    CHARGING = "charging"
    DISCHARGING = "discharging"
    FULL = "full"
    NOT_CHARGING = "not-charging"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Supply:
    name: str
    values: Mapping[str, str]

    @property
    def type(self) -> str:
        return self.values.get("type", "")

    def integer(self, attribute: str) -> int | None:
        value = self.values.get(attribute)
        try:
            return int(value) if value is not None else None
        except ValueError:
            return None


@dataclass(frozen=True, slots=True)
class Reading:
    """The battery's state, with the charger's word where the battery has none."""

    percentage: float | None
    state: State
    charger_online: bool
    power_w: float | None


async def read_supply(path: anyio.Path) -> Supply:
    values: dict[str, str] = {}
    for attribute in ATTRIBUTES:
        try:
            values[attribute] = (await (path / attribute).read_text()).strip()
        except OSError:
            # Absent on this supply, or the driver refused the read (ENODATA
            # while the gauge starts): the next sample tries again.
            continue
    return Supply(path.name, values)


async def read_all(root: anyio.Path) -> list[Supply]:
    if not await root.is_dir():
        return []
    return [await read_supply(path) async for path in root.iterdir()]


def pick(supplies: list[Supply], name: str, types: tuple[str, ...]) -> Supply | None:
    """The supply called *name*, or without a name the first of one of *types* with a status."""
    for supply in supplies:
        if name and supply.name == name:
            return supply
        if not name and supply.type in types and "status" in supply.values:
            return supply
    return None


_STATES: Final = {
    "Charging": State.CHARGING,
    "Discharging": State.DISCHARGING,
    "Full": State.FULL,
    "Not charging": State.NOT_CHARGING,
}


def estimated(battery: Supply, profile: Profile, resistance_uohm: int) -> float | None:
    """The charge from *profile* at the battery's rest voltage, or ``None`` without the readings for it.

    The averages, not the instant values: the gauge takes both over the
    same window, so a load step does not pair one voltage with another
    moment's current.
    """
    voltage = battery.integer("voltage_avg")
    current = battery.integer("current_avg")
    temp = battery.integer("temp")
    if voltage is None or current is None or temp is None:
        return None
    return round(percentage(profile, rest_voltage(voltage, current, resistance_uohm), temp), 1)


def ceiling_voltage(battery: Supply, resistance_uohm: int) -> int | None:
    """The voltage a ceiling compares: the rest voltage once *resistance_uohm* is known, else the terminal voltage.

    Charge current lifts the terminal voltage by I x R: on fp4, 1 A puts a
    cell at 73 % over 4.35 V, and a terminal ceiling cuts charging there.
    The instant values, not the averages: the ceiling acts within a reading.
    """
    voltage = battery.integer("voltage_now")
    current = battery.integer("current_now")
    if voltage is None or current is None or resistance_uohm <= 0:
        return voltage
    return rest_voltage(voltage, current, resistance_uohm)


def derive(
    battery: Supply | None,
    charger: Supply | None,
    profile: Profile | None = None,
    resistance_uohm: int = 0,
) -> Reading:
    """What the phone is doing, from the battery and the charger.

    The FP4's gauge reports ``Unknown`` status while the charger says
    ``Charging`` (croshome#28). The battery's own word wins when it has one;
    otherwise the charger's, then the sign of the battery current. With a
    *profile*, the percentage is the estimate from it (croshome#48), and the
    gauge's own only when the readings for it are missing.
    """
    charger_online = charger is not None and charger.values.get("online") == "1"
    state = State.UNKNOWN
    if battery is not None:
        state = _STATES.get(battery.values.get("status", ""), State.UNKNOWN)
    if state is State.UNKNOWN and charger is not None and charger_online:
        state = _STATES.get(charger.values.get("status", ""), State.UNKNOWN)
    current = battery.integer("current_now") if battery else None
    if state is State.UNKNOWN and current is not None and current != 0:
        state = State.CHARGING if current > 0 else State.DISCHARGING
    capacity = battery.integer("capacity") if battery else None
    estimate = estimated(battery, profile, resistance_uohm) if battery and profile else None
    voltage = battery.integer("voltage_now") if battery else None
    power = voltage * current / 1e12 if voltage is not None and current is not None else None
    return Reading(
        percentage=estimate if estimate is not None else float(capacity) if capacity is not None else None,
        state=state,
        charger_online=charger_online,
        power_w=power,
    )


async def screen_on(backlights: anyio.Path) -> bool:
    """Whether any backlight is powered and lit. No backlight reads as on."""
    if not await backlights.is_dir():
        return True
    found = False
    async for light in backlights.iterdir():
        found = True
        try:
            power = int((await (light / "bl_power").read_text()).strip())
            brightness = int((await (light / "brightness").read_text()).strip())
        except OSError, ValueError:
            return True
        if power == 0 and brightness > 0:
            return True
    return not found
