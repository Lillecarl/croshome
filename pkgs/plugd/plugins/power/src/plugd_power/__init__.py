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
from dbus_fast import DBusError, Variant
from dbus_fast.annotations import DBusBool, DBusDouble, DBusSignature, DBusStr
from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_method, dbus_property

from plugd import Context, NoReply, Plugin, Stamp, caller, stamp
from plugd.manager import MANAGE_ACTION
from plugd_power import charged
from plugd_power.details import Value, details, variants
from plugd_power.estimate import Profile, load_profile
from plugd_power.events import Sampled
from plugd_power.guard import CEILING_BEHAVIOUR, Ceiling, ceiling_step, heat_level
from plugd_power.limit import Behaviour, active, bracketed, decide
from plugd_power.pps import FIXED_ONLINE, PPS_ONLINE, Range, Seek, pps_offered, seek_step
from plugd_power.replug import leave_source, reclaim_sink, replug
from plugd_power.supply import Reading, State, Supply, ceiling_voltage, derive, pick, read_all, screen_on
from plugd_power.uevent import Uevent, listen

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

INTERFACE: Final = "dev.lillecarl.plugd.Power1"
ERROR_REFUSED: Final = f"{INTERFACE}.Error.Refused"
PORT_MODES: Final = ("sink", "dual", "source")
BATTERY_TYPES: Final = ("Battery",)
CHARGER_TYPES: Final = ("USB", "Mains", "USB_C", "USB_PD", "Wireless")
PD_SUPPLY_PREFIX: Final = "tcpm-source-psy-"
HOT: Final = 2
#: The battery heat level that stops charging.
STOP: Final = 3
#: The cold level that stops charging.
COLD: Final = 2

# The running discharge, so a restart goes on with it (croshome#43).
DISCHARGE_TABLE: Final = "CREATE TABLE IF NOT EXISTS power_discharge (floor_uv INTEGER NOT NULL)"
# Whether the charge limit rests the battery: inside its band the limit keeps
# what it finds, and a restart finds auto (fp4 2026-12-29 02:18: resting at
# 79.4 %, restarted, charged to 82.1 %).
LIMIT_TABLE: Final = "CREATE TABLE IF NOT EXISTS power_limit (holds INTEGER NOT NULL)"
SCHEMA: Final = (
    """CREATE TABLE IF NOT EXISTS power_sample (
        boot_id TEXT NOT NULL, boottime_ns INTEGER NOT NULL, wall_ns INTEGER NOT NULL,
        supply TEXT NOT NULL, status TEXT, online INTEGER, capacity INTEGER,
        voltage_uv INTEGER, ocv_uv INTEGER, current_ua INTEGER, current_avg_ua INTEGER,
        temp_dc INTEGER, screen_on INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS power_event (
        boot_id TEXT NOT NULL, boottime_ns INTEGER NOT NULL, wall_ns INTEGER NOT NULL,
        supply TEXT NOT NULL, action TEXT NOT NULL, properties TEXT NOT NULL)""",
    DISCHARGE_TABLE,
    LIMIT_TABLE,
    charged.TABLE,
)
INSERT_SAMPLE: Final = "INSERT INTO power_sample VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
INSERT_EVENT: Final = "INSERT INTO power_event VALUES (?,?,?,?,?,?)"
UNKNOWN_NUMBER: Final = -1.0

SupplyAttributes = Annotated[dict[str, dict[str, str]], DBusSignature("a{sa{ss}}")]
DetailsDict = Annotated[dict[str, Variant], DBusSignature("a{sv}")]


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

    @dbus_property(name="Details", access=PropertyAccess.READ)
    def details(self) -> DetailsDict:
        """Battery, charger and USB PD numbers for a panel; absent keys are not reported."""
        return variants(self._plugin.details)

    @dbus_property(name="PortMode", access=PropertyAccess.READ)
    def port_mode(self) -> DBusStr:
        """The USB-C port's role: sink (receive only), dual (also powers a USB device) or source (power bank)."""
        return "source" if self._plugin.power_bank else self._plugin.port_mode

    @dbus_method(name="SetPortMode")
    async def set_port_mode(self, mode: DBusStr) -> NoReply:
        """Set the port's role; source is power bank mode, with its floor and heat stop."""
        await self._plugin.ctx.authorize(caller(), MANAGE_ACTION)
        await self._plugin.set_port_mode(mode)

    @dbus_property(name="Replugging", access=PropertyAccess.READ)
    def replugging(self) -> DBusBool:
        """plugd wrote the port a moment ago: a charger change now is plugd's, not a cable's."""
        return self._plugin.replugging

    @dbus_property(name="PowerBank", access=PropertyAccess.READ)
    def power_bank(self) -> DBusBool:
        """Whether the phone supplies power over USB-C."""
        return self._plugin.power_bank

    @dbus_method(name="StartPowerBank")
    async def start_power_bank(self) -> NoReply:
        """Supply power over USB-C, until StopPowerBank, the floor, heat or plugd's stop."""
        await self._plugin.ctx.authorize(caller(), MANAGE_ACTION)
        await self._plugin.start_power_bank()

    @dbus_method(name="StopPowerBank")
    async def stop_power_bank(self) -> NoReply:
        await self._plugin.ctx.authorize(caller(), MANAGE_ACTION)
        await self._plugin.stop_power_bank("asked")

    @dbus_method(name="ShipMode")
    async def ship_mode(self) -> NoReply:
        """Power off with the battery cut from the board, for storage.

        The phone stays off, its power key included, until a charger is
        plugged in. Refused when the charger has no ship mode.
        """
        await self._plugin.ctx.authorize(caller(), MANAGE_ACTION)
        await self._plugin.ship()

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
        #: Powers the phone off once ShipMode has armed the charger.
        systemctl: str = "systemctl"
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
        #: The cell's OCV table: a profile in ``plugd_power/profiles`` by name, or a
        #: JSON file by path (:func:`plugd_power.estimate.parse_profile`). With one,
        #: the percentage is plugd's estimate, not the gauge's. Empty is off.
        battery_profile: str = ""
        #: The resistance between the cell and the gauge, in µΩ, for the rest voltage.
        battery_resistance_uohm: int = 0
        #: Lower the charge current (the charger's ``constant_charge_current``)
        #: when the battery, or the skin zone named here, is warm or hot.
        heat_guard: bool = False
        thermal: str = "/sys/class/thermal"
        skin_zone: str = ""
        #: Tenths of a degree Celsius where the battery, and the skin, count as warm and hot.
        battery_warm_dc: int = 420
        battery_hot_dc: int = 450
        skin_warm_dc: int = 450
        skin_hot_dc: int = 500
        #: How far below a threshold the temperature must fall to leave its level.
        heat_hysteresis_dc: int = 20
        #: Charge current in µA when cool, warm and hot.
        cool_current_ua: int = 1950000
        warm_current_ua: int = 1000000
        hot_current_ua: int = 500000
        #: With the heat guard, a battery at or above this does not charge, as
        #: the cell's JEITA bands say. 0 turns the stop off. Needs ``charge_behaviour``.
        battery_stop_dc: int = 550
        #: With the heat guard, a cold battery charges slowly at or below
        #: *battery_chilly_dc* and not at all at or below *battery_cold_dc*,
        #: as the cell's JEITA bands say. Needs ``charge_behaviour``.
        cold_guard: bool = False
        battery_chilly_dc: int = 120
        battery_cold_dc: int = 50
        chilly_current_ua: int = 780000
        #: Drain the battery above this voltage in µV, and above *hot_ceiling_uv*
        #: when hot. 0 turns a ceiling off. Needs ``charge_behaviour``.
        ceiling_uv: int = 0
        hot_ceiling_uv: int = 0
        ceiling_hysteresis_uv: int = 100000
        #: The charger's float voltage in µV (``constant_charge_voltage``): the
        #: charger itself ends a charge there, with or without plugd. The driver
        #: sets the battery's design voltage at boot; plugd writes this one back.
        #: It stays after plugd stops. 0 leaves the driver's.
        float_voltage_uv: int = 0
        #: Charge through a PPS contract, stepped by the battery current, when the source offers one.
        pps: bool = False
        #: The tcpm supply; empty picks the first named ``tcpm-source-psy-*``.
        pd_supply: str = ""
        pps_min_uv: int = 5000000
        pps_max_uv: int = 9000000
        pps_step_uv: int = 200000
        pps_current_ua: int = 2000000
        pps_tolerance: float = 0.97
        #: Seconds between PPS steps, which also renew the contract; under 10.
        pps_interval: float = 5.0
        #: Seconds before the stepper seeks again from the top.
        pps_reseek: float = 300.0
        #: A Type-C port, such as ``port0``, to replug when it has no partner:
        #: *replug_after* seconds after the start, and when the charge limit
        #: lets charging resume. Empty is off.
        typec: str = "/sys/class/typec"
        replug_port: str = ""
        #: The port's role at start, which a replug ends in: sink receives
        #: only, so a dual-role power bank can never draw from the phone;
        #: dual also powers a USB device. SetPortMode changes it.
        replug_role: str = "sink"
        #: A Type-C port that power bank mode makes a source; empty is off.
        power_bank_port: str = ""
        #: Power bank mode stops at this battery percentage.
        power_bank_floor: float = 20.0
        replug_after: float = 20.0
        replug_hold: float = 3.0
        #: The longest gap between two battery samples that still counts the
        #: charge between them; over the idle interval, under a sleep.
        count_gap: float = 600.0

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
        #: The first charge control pass since start ran; it clears a hold an
        #: earlier plugd left when killed before its stop hook (croshome#43).
        self._reconciled = False
        self._no_behaviour_logged = False
        self._ceiling = Ceiling.CLEAR
        self._ceiling_holds = False
        self._battery_heat = 0
        self._skin_heat = 0
        self._heat = 0
        self._cold = 0
        #: The cold guard or the heat stop holds charging off.
        self._temperature_holds = False
        #: The charge limit holds charging off: what a ceiling, the cold guard or a
        #: discharge hands back to when it ends, inside the limit's band.
        self._limit_holds = False
        #: The charge current plugd lowered from the cool one, to restore on stop.
        self._lowered: anyio.Path | None = None
        self._float_voltage_failed = False
        self._skin: anyio.Path | None = None
        self._pps_supply: anyio.Path | None = None
        # The sampler, uevents and D-Bus calls all refresh; interleaved, one
        # refresh's write to charge_behaviour can land after a newer one's.
        self._refreshing = anyio.Lock()
        #: run() loaded the state an earlier plugd kept. The interface is on the
        #: bus before that, and a refresh ahead of it lost the limit's hold.
        self._loaded = anyio.Event()
        #: A write since the last refresh cycled the port's contract, so a
        #: charger drop that refresh sees is plugd's own (croshome#49).
        self._port_written = False
        #: Replugging: a port write holds it for one ``replug_hold`` after it
        #: (croshome#54). A power bank that a replug wakes is no person's plug.
        self.replugging = False
        self._replugging_until = 0.0
        self._replug_marked = anyio.Event()
        #: D-Bus calls still arrive during and after stop: they write nothing.
        self._stopped = False
        self.power_bank = False
        #: A partner was on the port during this power bank run.
        self._bank_partner = False
        #: The port's role outside power bank mode.
        self.port_mode = config.replug_role
        #: A reclaim ran since the partner attached.
        self._reclaimed = False
        self._profile: Profile | None = None
        self.details: dict[str, Value] = {}
        self._charged: charged.Charged | None = None
        self._interface = PowerInterface(self)
        ctx.export(self._interface)

    def _uevents(self) -> AsyncIterator[Uevent]:
        return listen("power_supply")

    async def refresh(self) -> list[Supply]:
        await self._loaded.wait()
        async with self._refreshing:
            if self._stopped:
                return await read_all(self._root)
            return await self._refresh()

    async def _refresh(self) -> list[Supply]:
        supplies = await read_all(self._root)
        charger = pick(supplies, self._config.charger, CHARGER_TYPES)
        reading = derive(
            pick(supplies, self._config.battery, BATTERY_TYPES),
            charger,
            self._profile,
            self._config.battery_resistance_uohm,
        )
        dropped = self.reading.charger_online and not reading.charger_online and not self._port_written
        self._port_written = False
        if reading != self.reading:
            if reading.state != self.reading.state:
                self.ctx.log.info("battery %s at %s %%", reading.state, reading.percentage)
            self.reading = reading
            self._interface.changed(reading)
        battery = pick(supplies, self._config.battery, BATTERY_TYPES)
        if charger is not None and self._config.heat_guard:
            await self._guard_heat(battery, self._root / charger.name / "constant_charge_current")
        if charger is not None and self._config.float_voltage_uv:
            await self._hold_float_voltage(self._root / charger.name / "constant_charge_voltage")
        if self.power_bank:
            refusal = self._power_bank_refusal() or await self._partner_left()
            if refusal:
                await self._leave_power_bank(refusal)
        controlled = (
            not self._reconciled
            or self.discharge_floor_uv
            or self._held
            or self._config.charge_limit > 0
            or self._config.ceiling_uv
            or self._cold
            or self._battery_heat >= STOP
            or self._temperature_holds
        )
        if charger is not None and controlled:
            voltage = ceiling_voltage(battery, self._config.battery_resistance_uohm) if battery else None
            await self._behave(self._root / charger.name / "charge_behaviour", reading, voltage)
        # A power bank can also drop out in the middle of a charge, with no
        # hold on charging: fp4 2026-12-28 10:21, the PPS contract restarted
        # and the bank let go 16 s later. A replug brought it back.
        if dropped and not self._port_written and self._held is None and not self.power_bank:
            await self._replug_now()
        if not self.power_bank:
            await self._reclaim_sink()
        self._publish_details(supplies)
        return supplies

    def _publish_details(self, supplies: list[Supply]) -> None:
        name = self._config.pd_supply
        pd = next(
            (s for s in supplies if s.name == name or (not name and s.name.startswith(PD_SUPPLY_PREFIX))),
            None,
        )
        values = details(
            pick(supplies, self._config.battery, BATTERY_TYPES),
            pick(supplies, self._config.charger, CHARGER_TYPES),
            pd,
            power_bank=self.power_bank,
            heat=self._heat,
            ceiling=self._ceiling.value,
            charged=self._charged,
        )
        if values != self.details:
            self.details = values
            self._interface.emit_properties_changed({"Details": variants(values)})

    async def _skin_temp_dc(self) -> int | None:
        if not self._config.skin_zone:
            return None
        if self._skin is None:
            async for zone in anyio.Path(self._config.thermal).glob("thermal_zone*"):
                try:
                    if (await (zone / "type").read_text()).strip() == self._config.skin_zone:
                        self._skin = zone / "temp"
                        break
                except OSError:
                    continue
            else:
                return None
        try:
            return int((await self._skin.read_text()).strip()) // 100
        except OSError, ValueError:
            return None

    async def _hold_float_voltage(self, control: anyio.Path) -> None:
        wanted = self._config.float_voltage_uv
        try:
            if int((await control.read_text()).strip()) == wanted:
                return
            await control.write_text(str(wanted))
        except (OSError, ValueError) as error:
            if not self._float_voltage_failed:
                self.ctx.log.warning("float voltage %s µV not set: %s", wanted, error)
            self._float_voltage_failed = True
            return
        self._float_voltage_failed = False
        self.ctx.log.info("float voltage set to %s µV", wanted)

    async def _guard_heat(self, battery: Supply | None, control: anyio.Path) -> None:
        config = self._config
        self._battery_heat = heat_level(
            battery.integer("temp") if battery else None,
            (config.battery_warm_dc, config.battery_hot_dc)
            + ((config.battery_stop_dc,) if config.battery_stop_dc > 0 else ()),
            config.heat_hysteresis_dc,
            self._battery_heat,
        )
        self._skin_heat = heat_level(
            await self._skin_temp_dc(),
            (config.skin_warm_dc, config.skin_hot_dc),
            config.heat_hysteresis_dc,
            self._skin_heat,
        )
        heat = min(max(self._battery_heat, self._skin_heat), HOT)
        if heat != self._heat:
            self.ctx.log.info("heat level %s (battery %s, skin %s)", heat, self._battery_heat, self._skin_heat)
            self._heat = heat
        if config.cold_guard:
            temp = battery.integer("temp") if battery else None
            # The heat levels mirrored: colder is higher.
            cold = heat_level(
                None if temp is None else -temp,
                (-config.battery_chilly_dc, -config.battery_cold_dc),
                config.heat_hysteresis_dc,
                self._cold,
            )
            if cold != self._cold:
                self.ctx.log.info("cold level %s at %s", cold, temp)
                self._cold = cold
        wanted = (config.cool_current_ua, config.warm_current_ua, config.hot_current_ua)[heat]
        if self._cold:
            wanted = min(wanted, config.chilly_current_ua)
        try:
            if int((await control.read_text()).strip()) == wanted:
                return
            await control.write_text(str(wanted))
        except OSError, ValueError:
            return
        self._lowered = None if wanted == config.cool_current_ua else control
        self.ctx.log.info("charge current %s µA at heat level %s", wanted, heat)

    def _power_bank_refusal(self) -> str:
        """Why power bank mode may not run now; empty when it may."""
        percentage = self.reading.percentage
        if percentage is not None and percentage <= self._config.power_bank_floor:
            return f"battery at {percentage} %, floor {self._config.power_bank_floor} %"
        if self._heat >= HOT:
            return "battery or skin hot"
        return ""

    async def _partner_left(self) -> str:
        """Why power bank mode ends because its partner left; empty while it may run.

        A port with no partner yet keeps supplying: the person turns the mode
        on, then plugs the device in.
        """
        port = anyio.Path(self._config.typec) / self._config.power_bank_port
        if await port.with_name(f"{port.name}-partner").exists():
            self._bank_partner = True
            return ""
        return "the partner left" if self._bank_partner else ""

    def _power_bank_control(self) -> anyio.Path:
        return anyio.Path(self._config.typec) / self._config.power_bank_port / "port_type"

    async def start_power_bank(self) -> None:
        if not self._config.power_bank_port:
            raise DBusError(ERROR_REFUSED, "no power bank port configured")
        await self.refresh()
        async with self._refreshing:
            refusal = "plugd is stopping" if self._stopped else self._power_bank_refusal()
            if refusal:
                raise DBusError(ERROR_REFUSED, refusal)
            if self.power_bank:
                return
            await self._power_bank_control().write_text("source")
            self._wrote_port()
            self.power_bank = True
            self._bank_partner = False
        self.ctx.log.info("power bank on")
        self._interface.emit_properties_changed({"PowerBank": True, "PortMode": "source"})

    async def set_port_mode(self, mode: str) -> None:
        if mode not in PORT_MODES:
            raise DBusError(ERROR_REFUSED, f"no port mode {mode!r}: one of {', '.join(PORT_MODES)}")
        if mode == "source":
            await self.start_power_bank()
            return
        if not self._config.power_bank_port:
            raise DBusError(ERROR_REFUSED, "no power bank port configured")
        async with self._refreshing:
            if self._stopped:
                raise DBusError(ERROR_REFUSED, "plugd is stopping")
            self.port_mode = mode
            if self.power_bank:
                await self._leave_power_bank("asked")
            else:
                control = self._power_bank_control()
                # tcpm ignores a write of the type the port has: no contract cycle.
                if bracketed(await control.read_text()) != mode:
                    self._wrote_port()
                await control.write_text(mode)
        self.ctx.log.info("port mode %s", mode)
        self._interface.emit_properties_changed({"PortMode": mode})

    async def stop_power_bank(self, reason: str) -> None:
        async with self._refreshing:
            if not self._stopped:
                await self._leave_power_bank(reason)

    async def _leave_power_bank(self, reason: str) -> None:
        if not self.power_bank:
            return
        self.power_bank = False
        self._wrote_port()
        await leave_source(self._power_bank_control(), self.port_mode, self._config.replug_hold)
        self.ctx.log.info("power bank off: %s", reason)
        self._interface.emit_properties_changed({"PowerBank": False, "PortMode": self.port_mode})

    async def ship(self) -> None:
        charger = pick(await read_all(self._root), self._config.charger, CHARGER_TYPES)
        arm = None if charger is None else self._root / charger.name / "arm_ship_mode"
        if charger is None or arm is None or not await arm.exists():
            raise DBusError(ERROR_REFUSED, "the charger has no ship mode")
        # The kernel sets ship mode only when the system powers off, so a
        # failed poweroff leaves the phone running and the arm in place.
        await arm.write_text("1")
        self.ctx.log.warning("ship mode armed on %s; powering off", charger.name)
        await anyio.run_process([self._config.systemctl, "poweroff"])

    async def start_discharge(self, floor: float) -> None:
        self.discharge_floor_uv = round(floor * 1e6)
        await self._keep_discharge()
        self.ctx.log.info("discharge floor %s V", floor)
        self._interface.emit_properties_changed({"DischargeFloor": floor})
        await self.refresh()

    async def _keep_discharge(self) -> None:
        # Here too: a Discharge call can come before run creates the tables.
        await self.ctx.store.execute(DISCHARGE_TABLE)
        await self.ctx.store.execute("DELETE FROM power_discharge")
        if self.discharge_floor_uv:
            await self.ctx.store.execute("INSERT INTO power_discharge VALUES (?)", (self.discharge_floor_uv,))

    async def _behave(self, control: anyio.Path, reading: Reading, voltage: int | None) -> None:
        try:
            current = active(await control.read_text())
        except OSError:
            if not self._no_behaviour_logged:
                self._no_behaviour_logged = True
                self.ctx.log.warning("charge control off: %s cannot be read", control)
            return
        freed = False
        config = self._config
        if not self._reconciled:
            self._reconciled = True
            # Start from auto, as a clean stop leaves it; the holds below set
            # again what still applies.
            if current is not None and current is not Behaviour.AUTO:
                self.ctx.log.info("charge control: %s left from before start, back to auto", current)
                await self._write(control, Behaviour.AUTO)
                current = Behaviour.AUTO
                freed = True
            inhibit = Behaviour.INHIBIT_CHARGE
            if (
                self._limit_holds
                and decide(reading.percentage, config.charge_limit, config.charge_resume, inhibit) is None
            ):
                self.ctx.log.info("charge limit: still resting at %s %% after a restart", reading.percentage)
                await self._write(control, inhibit)
                current = inhibit
                freed = False
        hot = self._heat >= HOT and config.hot_ceiling_uv > 0
        ceiling = ceiling_step(
            voltage,
            config.hot_ceiling_uv if hot else config.ceiling_uv,
            config.ceiling_hysteresis_uv,
            self._ceiling,
        )
        if ceiling is not self._ceiling:
            self.ctx.log.info("voltage ceiling: %s at %s µV", ceiling, voltage)
            self._ceiling = ceiling
        held = CEILING_BEHAVIOUR.get(ceiling)
        if held is not None:
            self._ceiling_holds = True
            if current is not held:
                await self._write(control, held)
            return
        released = False
        if self._ceiling_holds:
            self._ceiling_holds = False
            current = await self._hand_back(control)
            released = current is Behaviour.AUTO
        if self._cold >= COLD or self._battery_heat >= STOP:
            if not self._temperature_holds:
                self.ctx.log.info("charging stops: battery %s", "cold" if self._cold >= COLD else "too hot")
            self._temperature_holds = True
            if current is not Behaviour.INHIBIT_CHARGE:
                await self._write(control, Behaviour.INHIBIT_CHARGE)
            return
        if self._temperature_holds:
            self._temperature_holds = False
            current = await self._hand_back(control)
            released = current is Behaviour.AUTO
        if self.discharge_floor_uv:
            if voltage is None or voltage > self.discharge_floor_uv:
                if current is not Behaviour.FORCE_DISCHARGE:
                    await self._write(control, Behaviour.FORCE_DISCHARGE)
                return
            self.ctx.log.info("discharge reached %s µV", voltage)
            self.discharge_floor_uv = 0
            await self._keep_discharge()
            self._interface.emit_properties_changed({"DischargeFloor": 0.0})
        if current is Behaviour.FORCE_DISCHARGE and self._held is not None:
            current = await self._hand_back(control)
            released = current is Behaviour.AUTO
        wanted = decide(reading.percentage, self._config.charge_limit, self._config.charge_resume, current)
        if wanted is not None:
            await self._write(control, wanted)
            self.ctx.log.info("charge limit: %s at %s %%", wanted, reading.percentage)
            self._keep_limit(wanted is Behaviour.INHIBIT_CHARGE)
            released = wanted is Behaviour.AUTO
        # A power bank cuts its output while anything holds charging off, as
        # the phone then draws almost nothing (FP4, 2026-12-28): a ceiling, the
        # cold guard, a discharge or the limit.
        if (released or (freed and (wanted or current) is Behaviour.AUTO)) and not self.power_bank:
            await self._replug_now()

    def _keep_limit(self, holds: bool) -> None:
        self._limit_holds = holds
        self.ctx.store.write("DELETE FROM power_limit")
        self.ctx.store.write("INSERT INTO power_limit VALUES (?)", (int(holds),))

    async def _hand_back(self, control: anyio.Path) -> Behaviour:
        """End another hold: rest if the limit holds charging off, else charge.

        Not plain auto: inside the limit's band the limit leaves the behaviour
        as it is, so auto there charges past the limit (fp4: the ceiling cleared
        at 79.4 % and charging ran to 81.2 %).
        """
        behaviour = Behaviour.INHIBIT_CHARGE if self._limit_holds else Behaviour.AUTO
        await self._write(control, behaviour)
        return behaviour

    async def _write(self, control: anyio.Path, behaviour: Behaviour) -> None:
        await control.write_text(behaviour.value)
        self._held = None if behaviour is Behaviour.AUTO else control

    async def stop(self) -> None:
        self._stopped = True
        # The supervisor cancels stop after STOP_GRACE, and a replug can hold
        # the lock longer: unshielded, stop would never hand charging back.
        with anyio.CancelScope(shield=True):
            async with self._refreshing:
                await self._stop()

    async def _stop(self) -> None:
        # Never leave the battery uncharged, or charging slowly, after plugd is gone.
        if self._held is not None:
            await self._write(self._held, Behaviour.AUTO)
        if self._lowered is not None:
            await self._lowered.write_text(str(self._config.cool_current_ua))
        if self._pps_supply is not None:
            await (self._pps_supply / "online").write_text(str(FIXED_ONLINE))
        if self.power_bank:
            self.power_bank = False
            await leave_source(self._power_bank_control(), self.port_mode, self._config.replug_hold)

    async def run(self) -> None:
        for statement in SCHEMA:
            await self.ctx.store.execute(statement)
        rows = await self.ctx.store.query("SELECT floor_uv FROM power_discharge")
        if rows and isinstance(floor := rows[0][0], int):
            self.discharge_floor_uv = floor
            self.ctx.log.info("discharge to %s µV goes on after a restart", floor)
            self._interface.emit_properties_changed({"DischargeFloor": floor / 1e6})
        self._charged = charged.stored(await self.ctx.store.query(charged.SELECT))
        rows = await self.ctx.store.query("SELECT holds FROM power_limit")
        self._limit_holds = self._config.charge_limit > 0 and bool(rows and rows[0][0])
        if self._config.battery_profile:
            try:
                self._profile = await load_profile(self._config.battery_profile)
            except (OSError, ValueError, KeyError, TypeError) as error:
                self.ctx.log.warning("battery profile %s unusable, using the gauge: %s", self._config.battery_profile, error)
        self._loaded.set()
        async with anyio.create_task_group() as tg:
            tg.start_soon(self._watch)
            tg.start_soon(self._end_replugging)
            if self._config.replug_port:
                tg.start_soon(self._replug)
            if self._config.pps:
                tg.start_soon(self._pps)
            await self._sample()

    async def _replug(self) -> None:
        await anyio.sleep(self._config.replug_after)
        # Here, not in _replug_now: _refresh calls that under the lock, and
        # an anyio lock is not reentrant.
        async with self._refreshing:
            if not self.power_bank:
                await self._replug_now()

    def _wrote_port(self) -> None:
        """Mark a write of plugd's own to the port, under the refresh lock.

        A reading the write changes comes from a later refresh, so the mark
        is on the bus before it.
        """
        self._port_written = True
        self._replugging_until = anyio.current_time() + self._config.replug_hold
        self._replug_marked.set()
        if not self.replugging:
            self.replugging = True
            self._interface.emit_properties_changed({"Replugging": True})

    async def _end_replugging(self) -> None:
        while True:
            await self._replug_marked.wait()
            self._replug_marked = anyio.Event()
            # tcpm announces no end to a contract cycle, and a partner that
            # never answers looks the same: the hold after the write ends it.
            await anyio.sleep(self._replugging_until - anyio.current_time())
            if anyio.current_time() >= self._replugging_until:
                self.replugging = False
                self._interface.emit_properties_changed({"Replugging": False})

    async def _reclaim_sink(self) -> None:
        if not self._config.replug_port:
            return
        port = anyio.Path(self._config.typec) / self._config.replug_port
        partner = port.with_name(f"{port.name}-partner")
        if not await partner.exists():
            self._reclaimed = False
            return
        # Once per partner: a PD device that can only sink would otherwise
        # detach and attach as the sink of every refresh.
        if self._reclaimed:
            return
        try:
            self._reclaimed = await reclaim_sink(port, self.port_mode, self._config.replug_hold, self.ctx.log)
            if self._reclaimed:
                self._wrote_port()
        except OSError as error:
            self.ctx.log.warning("attaching %s as the sink failed: %s", port, error)

    async def _replug_now(self) -> None:
        if not self._config.replug_port:
            return
        port = anyio.Path(self._config.typec) / self._config.replug_port
        try:
            if await replug(port, self.port_mode, self._config.replug_hold, self.ctx.log):
                self._wrote_port()
        except OSError as error:
            # It may have failed after the source write.
            self._wrote_port()
            self.ctx.log.warning("replug of %s failed: %s", port, error)

    async def _pd_path(self) -> anyio.Path | None:
        if self._config.pd_supply:
            return self._root / self._config.pd_supply
        async for path in self._root.iterdir():
            if path.name.startswith(PD_SUPPLY_PREFIX):
                return path
        return None

    async def _pps_wanted(self, pd: anyio.Path) -> bool:
        """Whether to charge over PPS now: offered, plugged in, and the charger left to charge."""
        supplies = await read_all(self._root)
        charger = pick(supplies, self._config.charger, CHARGER_TYPES)
        if charger is None or charger.values.get("online") != "1":
            return False
        try:
            usb_type = await (pd / "usb_type").read_text()
            behaviour = active(await (self._root / charger.name / "charge_behaviour").read_text())
        except OSError:
            return False
        return pps_offered(usb_type) and behaviour in (Behaviour.AUTO, None)

    async def _pps(self) -> None:
        config = self._config
        steps = Range(config.pps_min_uv, config.pps_max_uv, config.pps_step_uv, config.pps_tolerance)
        seek: Seek | None = None
        sought = 0.0
        while True:
            await anyio.sleep(config.pps_interval)
            pd = await self._pd_path()
            if pd is None:
                continue
            try:
                if not await self._pps_wanted(pd):
                    if self._pps_supply is not None:
                        self._pps_supply = None
                        seek = None
                        await (pd / "online").write_text(str(FIXED_ONLINE))
                        self.ctx.log.info("PPS off")
                    continue
                if self._pps_supply is None:
                    await (pd / "online").write_text(str(PPS_ONLINE))
                    self._pps_supply = pd
                    await (pd / "current_now").write_text(str(config.pps_current_ua))
                    seek, sought = None, anyio.current_time()
                    self.ctx.log.info("PPS on at %s µA", config.pps_current_ua)
                if anyio.current_time() - sought > config.pps_reseek:
                    seek, sought = None, anyio.current_time()
                battery = pick(await read_all(self._root), config.battery, BATTERY_TYPES)
                battery_ua = (battery.integer("current_now") if battery else None) or 0
                before = seek
                seek = seek_step(seek, battery_ua, steps)
                await (pd / "voltage_now").write_text(str(seek.voltage_uv))
                if before is None or before.voltage_uv != seek.voltage_uv:
                    self.ctx.log.info("PPS %s µV, battery %s µA", seek.voltage_uv, battery_ua)
            except OSError as error:
                # tcpm refuses a request while a negotiation runs: the next tick asks again.
                self.ctx.log.warning("PPS request failed: %s", error)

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
            self._count(supplies, when)
            self.ctx.publish(Sampled(when, lit))
            # The gauge announces status changes, not new readings: a sample
            # needs a timer. Charging keeps the short one, so the charge
            # limit overshoots by at most one interval.
            busy = lit or self.reading.state is State.CHARGING
            await anyio.sleep(self._config.interval if busy else self._config.idle_interval)

    def _count(self, supplies: list[Supply], when: Stamp) -> None:
        battery = pick(supplies, self._config.battery, BATTERY_TYPES)
        if battery is None:
            return
        self._charged = charged.count(
            self._charged, when, battery.integer("current_now"), round(self._config.count_gap * 1e9)
        )
        self.ctx.store.write("DELETE FROM power_charged")
        self.ctx.store.write("INSERT INTO power_charged VALUES (?,?,?,?,?)", charged.row(self._charged))
        self._publish_details(supplies)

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
