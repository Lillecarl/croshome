"""Plugins the tests run. The package name lets the watchdog blame them."""

from __future__ import annotations

import time
from dataclasses import dataclass

import anyio
from dbus_fast.annotations import DBusStr
from dbus_fast.service import ServiceInterface, dbus_method

from plugd import Context, Event, Plugin, caller, on

#: The newest instance of each plugin class, so a test can look inside.
instances: dict[str, Plugin] = {}


@dataclass(frozen=True, slots=True)
class Tick(Event):
    n: int


@dataclass(frozen=True, slots=True)
class Block(Event):
    seconds: float


class EchoInterface(ServiceInterface):
    def __init__(self, plugin: Echo) -> None:
        super().__init__("dev.lillecarl.plugd.test.Echo")
        self._plugin = plugin

    @dbus_method(name="Echo")
    def echo(self, text: DBusStr) -> DBusStr:
        return f"{self._plugin.ctx.config.prefix}{text}"  # type: ignore[attr-defined]

    @dbus_method(name="WhoAmI")
    async def who_am_i(self) -> DBusStr:
        await anyio.lowlevel.checkpoint()
        return caller()

    @dbus_method(name="Instance")
    def instance(self) -> DBusStr:
        return str(id(self._plugin))


class Echo(Plugin):
    @dataclass(frozen=True, slots=True)
    class Config:
        prefix: str = ""

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        self.ticks: list[int] = []
        self.got_tick = anyio.Event()
        self.stopped = False
        instances[ctx.name] = self
        ctx.export(EchoInterface(self))

    async def stop(self) -> None:
        self.stopped = True

    @on(Tick)
    async def on_tick(self, event: Tick) -> None:
        self.ticks.append(event.n)
        self.got_tick.set()

    @on(Block)
    async def on_block(self, event: Block) -> None:
        block(event.seconds)


def block(seconds: float) -> None:
    time.sleep(seconds)  # the blocking call the watchdog must name


@dataclass(frozen=True, slots=True)
class Crash(Event):
    pass


class Crashes(Plugin):
    """Fails after it is up, from a hook."""

    @on(Crash)
    async def on_crash(self, event: Crash) -> None:
        raise RuntimeError("boom")


class BrokenInit(Plugin):
    def __init__(self, ctx: Context) -> None:
        raise ValueError("cannot start")
