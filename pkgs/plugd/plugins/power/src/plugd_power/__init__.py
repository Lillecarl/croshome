"""The battery and its chargers: live state on D-Bus, and a cheap log for later reading.

Each supply change the kernel announces becomes a ``power_event`` row; a
timer adds ``power_sample`` rows, less often with the screen off. Rows go
through the core's batched store, so the log costs one flash sync per flush.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Final

import anyio
from dbus_fast.annotations import DBusBool, DBusDouble, DBusSignature, DBusStr
from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_method, dbus_property
from plugd import Context, NoReply, Plugin, caller, stamp
from plugd.manager import MANAGE_ACTION

from plugd_power.limit import Behaviour, active, decide
from plugd_power.supply import Reading, State, Supply, derive, pick, read_all, screen_on
from plugd_power.uevent import Uevent, listen

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

INTERFACE: Final = "dev.lillecarl.plugd.Power1"
BATTERY_TYPES: Final = ("Battery",)
CHARGER_TYPES: Final = ("USB", "Mains", "USB_C", "USB_PD", "Wireless")

SCHEMA: Final = (
    """CREATE TABLE IF NOT EXISTS power_sample (
        boot_id TEXT NOT NULL, boottime_ns INTEGER NOT NULL, wall_ns INTEGER NOT NULL,
        supply TEXT NOT NULL, status TEXT, online INTEGER, capacity INTEGER,
        voltage_uv INTEGER, ocv_uv INTEGER, current_ua INTEGER, current_avg_ua INTEGER,
        temp_dc INTEGER, screen_on INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS power_event (
        boot_id TEXT NOT NULL, boottime_ns INTEGER NOT NULL, wall_ns INTEGER NOT NULL,
        supply TEXT NOT NULL, action TEXT NOT NULL, properties TEXT NOT NULL)""",
)
INSERT_SAMPLE: Final = "INSERT INTO power_sample VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
INSERT_EVENT: Final = "INSERT INTO power_event VALUES (?,?,?,?,?,?)"
UNKNOWN_NUMBER: Final = -1.0

SupplyAttributes = Annotated[dict[str, dict[str, str]], DBusSignature("a{sa{ss}}")]


class PowerInterface(ServiceInterface):
    def __init__(self, plugin: Power) -> None:
        super().__init__(INTERFACE)
        self._plugin = plugin

    @dbus_property(name="Percentage", access=PropertyAccess.READ)
    def percentage(self) -> DBusDouble:
        """The gauge's capacity; -1 when it gives none."""
        value = self._plugin.reading.percentage
        return UNKNOWN_NUMBER if value is None else value

    @dbus_property(name="State", access=PropertyAccess.READ)
    def state(self) -> DBusStr:
        return self._plugin.reading.state.value

    @dbus_property(name="ChargerOnline", access=PropertyAccess.READ)
    def charger_online(self) -> DBusBool:
        return self._plugin.reading.charger_online

    @dbus_property(name="PowerWatts", access=PropertyAccess.READ)
    def power_watts(self) -> DBusDouble:
        """Into the battery when positive, out of it when negative; -1 when unknown."""
        value = self._plugin.reading.power_w
        return UNKNOWN_NUMBER if value is None else value

    @dbus_property(name="DischargeFloor", access=PropertyAccess.READ)
    def discharge_floor(self) -> DBusDouble:
        """The battery voltage a running discharge stops at; 0 when none runs."""
        return self._plugin.discharge_floor_uv / 1e6

    @dbus_method(name="Discharge")
    async def discharge(self, floor: DBusDouble) -> NoReply:
        """Run from the battery with the charger in, until it falls to *floor* volts.

        For a full discharge curve in the log without unplugging. Charging
        returns at the floor, on StopDischarge, and when plugd stops.
        """
        await self._plugin.ctx.authorize(caller(), MANAGE_ACTION)
        await self._plugin.start_discharge(floor)

    @dbus_method(name="StopDischarge")
    async def stop_discharge(self) -> NoReply:
        await self._plugin.ctx.authorize(caller(), MANAGE_ACTION)
        await self._plugin.start_discharge(0.0)

    @dbus_method(name="Supplies")
    async def supplies(self) -> SupplyAttributes:
        """Every supply's raw attributes, read now."""
        supplies = await self._plugin.refresh()
        return {supply.name: dict(supply.values) for supply in supplies}

    def changed(self, reading: Reading) -> None:
        self.emit_properties_changed(
            {
                "Percentage": UNKNOWN_NUMBER if reading.percentage is None else reading.percentage,
                "State": reading.state.value,
                "ChargerOnline": reading.charger_online,
                "PowerWatts": UNKNOWN_NUMBER if reading.power_w is None else reading.power_w,
            }
        )


class Power(Plugin):
    @dataclass(frozen=True, slots=True)
    class Config:
        sysfs: str = "/sys/class/power_supply"
        backlight: str = "/sys/class/backlight"
        #: A supply name; empty picks the first battery with a status.
        battery: str = ""
        #: A supply name; empty picks the first USB or mains supply with a status.
        charger: str = ""
        #: Seconds between samples with the screen on, and with it off.
        interval: float = 60.0
        idle_interval: float = 300.0
        #: Stop charging at this percentage and run from the charger; 0 is off.
        #: Needs ``charge_behaviour`` on the charger.
        charge_limit: float = 0.0
        #: Charge again at or below this percentage.
        charge_resume: float = 75.0

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        config = ctx.config
        if not isinstance(config, Power.Config):
            raise TypeError(config)
        self._config = config
        self._root = anyio.Path(config.sysfs)
        self._backlights = anyio.Path(config.backlight)
        self.reading = Reading(None, State.UNKNOWN, charger_online=False, power_w=None)
        #: The control plugd set to something other than auto, to undo on stop.
        self._held: anyio.Path | None = None
        self.discharge_floor_uv = 0
        self._no_behaviour_logged = False
        self._interface = PowerInterface(self)
        ctx.export(self._interface)

    def _uevents(self) -> AsyncIterator[Uevent]:
        return listen("power_supply")

    async def refresh(self) -> list[Supply]:
        supplies = await read_all(self._root)
        charger = pick(supplies, self._config.charger, CHARGER_TYPES)
        reading = derive(pick(supplies, self._config.battery, BATTERY_TYPES), charger)
        if reading != self.reading:
            if reading.state != self.reading.state:
                self.ctx.log.info("battery %s at %s %%", reading.state, reading.percentage)
            self.reading = reading
            self._interface.changed(reading)
        if charger is not None and (self.discharge_floor_uv or self._held or self._config.charge_limit > 0):
            battery = pick(supplies, self._config.battery, BATTERY_TYPES)
            voltage = battery.integer("voltage_now") if battery else None
            await self._behave(self._root / charger.name / "charge_behaviour", reading, voltage)
        return supplies

    async def start_discharge(self, floor: float) -> None:
        self.discharge_floor_uv = round(floor * 1e6)
        self.ctx.log.info("discharge floor %s V", floor)
        self._interface.emit_properties_changed({"DischargeFloor": floor})
        await self.refresh()

    async def _behave(self, control: anyio.Path, reading: Reading, voltage: int | None) -> None:
        try:
            current = active(await control.read_text())
        except OSError:
            if not self._no_behaviour_logged:
                self._no_behaviour_logged = True
                self.ctx.log.warning("charge control off: %s cannot be read", control)
            return
        if self.discharge_floor_uv:
            if voltage is None or voltage > self.discharge_floor_uv:
                if current is not Behaviour.FORCE_DISCHARGE:
                    await self._write(control, Behaviour.FORCE_DISCHARGE)
                return
            self.ctx.log.info("discharge reached %s µV", voltage)
            self.discharge_floor_uv = 0
            self._interface.emit_properties_changed({"DischargeFloor": 0.0})
        if current is Behaviour.FORCE_DISCHARGE and self._held is not None:
            # A discharge that ended or was stopped: charge, then the limit decides.
            await self._write(control, Behaviour.AUTO)
            current = Behaviour.AUTO
        wanted = decide(reading.percentage, self._config.charge_limit, self._config.charge_resume, current)
        if wanted is not None:
            await self._write(control, wanted)
            self.ctx.log.info("charge limit: %s at %s %%", wanted, reading.percentage)

    async def _write(self, control: anyio.Path, behaviour: Behaviour) -> None:
        await control.write_text(behaviour.value)
        self._held = None if behaviour is Behaviour.AUTO else control

    async def stop(self) -> None:
        # Never leave the battery uncharged after plugd is gone.
        if self._held is not None:
            await self._write(self._held, Behaviour.AUTO)

    async def run(self) -> None:
        for statement in SCHEMA:
            await self.ctx.store.execute(statement)
        async with anyio.create_task_group() as tg:
            tg.start_soon(self._watch)
            await self._sample()

    async def _sample(self) -> None:
        while True:
            supplies = await self.refresh()
            lit = await screen_on(self._backlights)
            when = stamp()
            for supply in supplies:
                self.ctx.store.write(
                    INSERT_SAMPLE,
                    (
                        when.boot_id,
                        when.boottime_ns,
                        when.wall_ns,
                        supply.name,
                        supply.values.get("status"),
                        supply.integer("online"),
                        supply.integer("capacity"),
                        supply.integer("voltage_now"),
                        supply.integer("voltage_ocv"),
                        supply.integer("current_now"),
                        supply.integer("current_avg"),
                        supply.integer("temp"),
                        int(lit),
                    ),
                )
            # The gauge announces status changes, not new readings: a sample
            # needs a timer. Charging keeps the short one, so the charge
            # limit overshoots by at most one interval.
            busy = lit or self.reading.state is State.CHARGING
            await anyio.sleep(self._config.interval if busy else self._config.idle_interval)

    async def _watch(self) -> None:
        async for event in self._uevents():
            when = stamp()
            name = event.properties.get("POWER_SUPPLY_NAME", event.devpath.rsplit("/", 1)[-1])
            self.ctx.store.write(
                INSERT_EVENT,
                (
                    when.boot_id,
                    when.boottime_ns,
                    when.wall_ns,
                    name,
                    event.action,
                    json.dumps(dict(event.properties), sort_keys=True),
                ),
            )
            await self.refresh()
