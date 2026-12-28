"""Vibration strength: one gain for every vibration of the phone's motor.

ff-memless scales each rumble's magnitude by the device's ``FF_GAIN``, and
the FP4's aw8695 driver drives the motor at that magnitude (mobile-nixos
fairphone-fp4 kernel patch 0049). One ``FF_GAIN`` write so sets the strength
of feedbackd's key taps, rings and notifications alike. The kernel forgets it
at boot; plugd keeps it and writes it again at start.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Final

import anyio
from dbus_fast import DBusError, ErrorType
from dbus_fast.annotations import DBusUInt32  # noqa: TC002 - dbus_fast reads the signature from it at run time
from dbus_fast.service import (
    PropertyAccess,
    ServiceInterface,
    dbus_method,
    dbus_property,
)
from plugd import Context, NoReply, Plugin, caller
from plugd.manager import MANAGE_ACTION

INTERFACE: Final = "dev.lillecarl.plugd.Haptics1"

EV_FF: Final = 0x15
FF_GAIN: Final = 0x60
FULL_GAIN: Final = 0xFFFF
FULL_STRENGTH: Final = 100
#: ``struct input_event`` on a 64-bit kernel: a timeval of two longs, then type, code and value.
INPUT_EVENT: Final = struct.Struct("=qqHHi")

SCHEMA: Final = "CREATE TABLE IF NOT EXISTS haptics_strength (id INTEGER PRIMARY KEY CHECK (id = 1), percent INTEGER NOT NULL)"
KEEP: Final = "INSERT INTO haptics_strength VALUES (1, ?) ON CONFLICT (id) DO UPDATE SET percent = excluded.percent"


def gain_event(percent: int) -> bytes:
    """The input event that sets the device's gain to *percent* of full."""
    return INPUT_EVENT.pack(
        0, 0, EV_FF, FF_GAIN, round(FULL_GAIN * percent / FULL_STRENGTH)
    )


async def find_event_device(input_class: anyio.Path, name: str) -> str | None:
    """The ``eventN`` whose device is called *name*, or None when none is."""
    async for event in input_class.glob("event*"):
        try:
            found = (await (event / "device" / "name").read_text()).strip()
        except OSError:
            continue
        if found == name:
            return event.name
    return None


class HapticsInterface(ServiceInterface):
    def __init__(self, plugin: Haptics) -> None:
        super().__init__(INTERFACE)
        self._plugin = plugin

    @dbus_property(name="Strength", access=PropertyAccess.READ)
    def strength(self) -> DBusUInt32:
        """Every vibration's strength, in percent of the motor's full drive."""
        return self._plugin.strength

    @dbus_method(name="SetStrength")
    async def set_strength(self, percent: DBusUInt32) -> NoReply:
        """Set every vibration's strength, kept across restarts; 0 is off."""
        await self._plugin.ctx.authorize(caller(), MANAGE_ACTION)
        if percent > FULL_STRENGTH:
            raise DBusError(ErrorType.INVALID_ARGS, f"{percent} is over 100 %")
        await self._plugin.set_strength(percent)


class Haptics(Plugin):
    @dataclass(frozen=True, slots=True)
    class Config:
        #: The input device's name, as ``/sys/class/input/eventN/device/name`` gives it.
        device: str = "aw8695-haptics"
        #: The strength until one is set.
        strength: int = 100
        input_class: str = "/sys/class/input"
        dev: str = "/dev/input"

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        config = ctx.config
        if not isinstance(config, Haptics.Config):
            raise TypeError(config)
        self.config = config
        self.strength = config.strength
        self._interface = HapticsInterface(self)
        ctx.export(self._interface)

    async def run(self) -> None:
        await self.ctx.store.execute(SCHEMA)
        rows = await self.ctx.store.query("SELECT percent FROM haptics_strength")
        if rows and isinstance(kept := rows[0][0], int):
            self.strength = kept
        await self._apply()
        self._interface.emit_properties_changed({"Strength": self.strength})
        await anyio.sleep_forever()

    async def set_strength(self, percent: int) -> None:
        self.strength = percent
        await self.ctx.store.execute(SCHEMA)
        await self.ctx.store.execute(KEEP, (percent,))
        self._interface.emit_properties_changed({"Strength": percent})
        await self._apply()

    async def _apply(self) -> None:
        event = await find_event_device(
            anyio.Path(self.config.input_class), self.config.device
        )
        if event is None:
            self.ctx.log.warning(
                "no input device %s: the strength waits for it", self.config.device
            )
            return
        await (anyio.Path(self.config.dev) / event).write_bytes(
            gain_event(self.strength)
        )
        self.ctx.log.info("vibration strength %d %% on %s", self.strength, event)
