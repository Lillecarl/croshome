"""The smallest plugd plugin: one D-Bus method that greets its caller."""

from __future__ import annotations

from dataclasses import dataclass

from dbus_fast.annotations import DBusStr
from dbus_fast.service import ServiceInterface, dbus_method

from plugd import Context, Plugin, caller


class HelloInterface(ServiceInterface):
    def __init__(self, greeting: str) -> None:
        super().__init__("dev.lillecarl.plugd.Hello1")
        self._greeting = greeting

    @dbus_method(name="Greet")
    def greet(self) -> DBusStr:
        return f"{self._greeting}, {caller()}"


class Hello(Plugin):
    @dataclass(frozen=True, slots=True)
    class Config:
        greeting: str = "hello"

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        config = ctx.config
        if not isinstance(config, Hello.Config):
            raise TypeError(config)
        ctx.export(HelloInterface(config.greeting))
