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
from plugd import Context, Plugin, stamp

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

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        config = ctx.config
        if not isinstance(config, Power.Config):
            raise TypeError(config)
        self._config = config
        self._root = anyio.Path(config.sysfs)
        self._backlights = anyio.Path(config.backlight)
        self.reading = Reading(None, State.UNKNOWN, charger_online=False, power_w=None)
        self._interface = PowerInterface(self)
        ctx.export(self._interface)

    def _uevents(self) -> AsyncIterator[Uevent]:
        return listen("power_supply")

    async def refresh(self) -> list[Supply]:
        supplies = await read_all(self._root)
        reading = derive(
            pick(supplies, self._config.battery, BATTERY_TYPES),
            pick(supplies, self._config.charger, CHARGER_TYPES),
        )
        if reading != self.reading:
            if reading.state != self.reading.state:
                self.ctx.log.info("battery %s at %s %%", reading.state, reading.percentage)
            self.reading = reading
            self._interface.changed(reading)
        return supplies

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
            # needs a timer.
            await anyio.sleep(self._config.interval if lit else self._config.idle_interval)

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
