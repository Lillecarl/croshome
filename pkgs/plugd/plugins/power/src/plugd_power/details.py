"""The battery panel's numbers: one dict, from the supplies plugd already reads."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Final

from dbus_fast import Variant

from plugd_power.limit import Behaviour, active
from plugd_power.pps import PPS_ONLINE, pps_offered

if TYPE_CHECKING:
    from plugd_power.charged import Charged
    from plugd_power.supply import Supply

INT32_MAX: Final = 2**31 - 1

#: A value of the panel dict; D-Bus carries each as a variant.
Value = int | str | bool


class BatteryMode(StrEnum):
    CHARGING = "charging"
    DISCHARGING = "discharging"
    #: On the charger, battery idle: the charge limit or a voltage ceiling.
    RESTING = "resting"
    #: On the charger, battery draining: a discharge or a voltage ceiling.
    DRAINING = "draining"
    #: Supplying another device over USB-C.
    SUPPLYING = "supplying"


def battery_mode(current_ua: int | None, behaviour: Behaviour | None, power_bank: bool) -> BatteryMode:
    if power_bank:
        return BatteryMode.SUPPLYING
    if behaviour is Behaviour.FORCE_DISCHARGE:
        return BatteryMode.DRAINING
    if behaviour is Behaviour.INHIBIT_CHARGE:
        return BatteryMode.RESTING
    return BatteryMode.CHARGING if current_ua is not None and current_ua > 0 else BatteryMode.DISCHARGING


def details(
    battery: Supply | None,
    charger: Supply | None,
    pd: Supply | None,
    *,
    power_bank: bool,
    heat: int,
    ceiling: str,
    charged: Charged | None = None,
) -> dict[str, Value]:
    """The panel's values; a key the hardware does not report is absent."""
    out: dict[str, Value] = {}

    def put(key: str, supply: Supply | None, attribute: str) -> None:
        value = supply.integer(attribute) if supply is not None else None
        if value is not None:
            out[key] = value

    put("battery_current_ua", battery, "current_now")
    put("battery_voltage_uv", battery, "voltage_now")
    put("battery_temp_dc", battery, "temp")
    put("charge_full_uah", battery, "charge_full")
    put("charge_uah", battery, "charge_now")
    capacity = battery.integer("capacity") if battery is not None else None
    full = out.get("charge_full_uah")
    if "charge_uah" not in out and capacity is not None and isinstance(full, int):
        # The FP4 gauge reports a percentage and the full charge, no charge_now.
        out["charge_uah"] = full * capacity // 100
        out["charge_estimated"] = True

    behaviour = active(charger.values.get("charge_behaviour", "")) if charger is not None else None
    if charger is not None:
        out["charger_online"] = charger.values.get("online") == "1"
        put("input_current_ua", charger, "current_now")
        put("charge_current_ua", charger, "constant_charge_current")
        if behaviour is not None:
            out["behaviour"] = behaviour.value
    current = out.get("battery_current_ua")
    out["battery_mode"] = battery_mode(current if isinstance(current, int) else None, behaviour, power_bank).value

    online = pd.integer("online") if pd is not None else None
    if pd is not None and online:
        out["pd_mode"] = "pps" if online == PPS_ONLINE else "fixed"
        put("pd_voltage_uv", pd, "voltage_now")
        put("pd_current_ua", pd, "current_now")
        out["pps_offered"] = pps_offered(pd.values.get("usb_type", ""))

    out["power_bank"] = power_bank
    out["heat_level"] = heat
    out["ceiling"] = ceiling
    if charged is not None:
        out["charged_uah"] = round(charged.charged_uah)
        out["charged_since_s"] = charged.since_wall_ns // 10**9
    return out


def variants(values: dict[str, Value]) -> dict[str, Variant]:
    def variant(value: Value) -> Variant:
        if isinstance(value, bool):
            return Variant("b", value)
        if isinstance(value, int):
            return Variant("i" if abs(value) <= INT32_MAX else "x", value)
        return Variant("s", value)

    return {key: variant(value) for key, value in values.items()}
