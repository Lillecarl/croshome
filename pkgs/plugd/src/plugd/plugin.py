from __future__ import annotations

import re
from abc import ABC
from dataclasses import dataclass
from types import FunctionType
from typing import TYPE_CHECKING, ClassVar, Final

import anyio

from plugd.events import Binding, Event

if TYPE_CHECKING:
    import logging
    from collections.abc import Awaitable, Callable

    from dbus_fast.aio import MessageBus
    from dbus_fast.service import ServiceInterface

    from plugd.auth import Authorizer
    from plugd.store import Store

BUS_NAME_PREFIX: Final = "dev.lillecarl.plugd"
OBJECT_PATH_PREFIX: Final = "/dev/lillecarl/plugd"

_PLUGIN_NAME = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")


@dataclass(frozen=True, slots=True)
class _Hook:
    event: type[Event]
    coalesce: bool


# Keyed by the undecorated function, so a hook survives no wrapper and needs
# no attribute set on the function.
_hooks: dict[Callable[..., Awaitable[None]], list[_Hook]] = {}


def on[E: Event, P: Plugin](
    event: type[E], *, coalesce: bool = False
) -> Callable[[Callable[[P, E], Awaitable[None]]], Callable[[P, E], Awaitable[None]]]:
    """Subscribe a plugin method to *event* and its subclasses.

    With *coalesce*, at most one event waits for this hook: a newer one
    replaces it. Use it for state ("battery is now 81 %"), not for a stream
    where every event counts.
    """

    def mark(fn: Callable[[P, E], Awaitable[None]]) -> Callable[[P, E], Awaitable[None]]:
        _hooks.setdefault(fn, []).append(_Hook(event, coalesce))
        return fn

    return mark


@dataclass(frozen=True, slots=True)
class NoConfig:
    """The settings of a plugin that takes none."""


def bus_name(plugin: str) -> str:
    """The well-known name of *plugin*: ``power-supply`` gives ``dev.lillecarl.plugd.PowerSupply``."""
    return f"{BUS_NAME_PREFIX}.{''.join(part.capitalize() for part in plugin.split('-'))}"


def object_path(plugin: str) -> str:
    return f"{OBJECT_PATH_PREFIX}/{plugin.replace('-', '_')}"


def check_name(plugin: str) -> str:
    if not _PLUGIN_NAME.fullmatch(plugin):
        raise ValueError(f"plugin name {plugin!r} is not lowercase words joined by '-'")
    return plugin


@dataclass(slots=True)
class Context:
    """What the core gives a plugin instance.

    The bus connection is the plugin's own: it owns :func:`bus_name` and
    disappears from the bus when the plugin stops.
    """

    name: str
    config: object
    log: logging.Logger
    bus: MessageBus
    store: Store
    authorizer: Authorizer
    publish: Callable[[Event], int]

    @property
    def path(self) -> str:
        return object_path(self.name)

    def export(self, interface: ServiceInterface, child: str = "") -> str:
        """Export *interface* at the plugin's object path, or below it at *child*."""
        path = f"{self.path}/{child}" if child else self.path
        self.bus.export(path, interface)
        return path

    async def authorize(self, sender: str, action: str) -> None:
        """Raise :exc:`plugd.auth.NotAuthorized` unless *sender* may do *action*."""
        await self.authorizer.require(sender, action)


class Plugin(ABC):  # noqa: B024 - every method has a default; subclassing is the contract
    """Base class of every plugd plugin.

    The core makes one instance per start, so a restart begins from a fresh
    object. ``__init__`` exports the plugin's interfaces with
    ``ctx.export``, so they answer as soon as the start returns. It does no
    other I/O: long work belongs in :meth:`run`.

    **Hooks**

    Methods marked with :func:`on` run one at a time in the plugin's own
    task, in arrival order.

    **Settings**

    :attr:`Config` is a dataclass. The core builds it from the plugin's
    section of the daemon's configuration and puts it in ``ctx.config``.
    """

    Config: ClassVar[type] = NoConfig

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    async def run(self) -> None:
        """The plugin's long-lived task. Returning leaves the hooks running."""
        await anyio.sleep_forever()

    async def stop(self) -> None:  # noqa: B027 - optional, like run()
        """Release what :meth:`run` held. The core gives it a few seconds."""


def bindings(plugin: Plugin) -> list[Binding]:
    """Every ``@on`` hook of *plugin*'s class and its bases, bound to *plugin*."""
    found: list[Binding] = []
    seen: set[str] = set()
    for cls in type(plugin).__mro__:
        for attr, fn in vars(cls).items():
            if attr in seen:
                continue
            seen.add(attr)
            if not isinstance(fn, FunctionType):
                continue
            for hook in _hooks.get(fn, ()):
                found.append(Binding(hook.event, hook.coalesce, fn.__get__(plugin)))
    return found
