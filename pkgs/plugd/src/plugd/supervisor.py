from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass, field
from enum import StrEnum
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Final

import anyio

from plugd import bus as dbus
from plugd.events import Hub, Mailbox, deliver
from plugd.plugin import Context, Plugin, bindings, bus_name, check_name

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from anyio.abc import TaskGroup, TaskStatus

    from plugd.auth import Authorizer
    from plugd.store import Store

ENTRY_POINT_GROUP: Final = "plugd.plugins"
STOP_GRACE: Final = 5.0

log = logging.getLogger("plugd")

type Settings = Mapping[str, object]  # one plugin's section of the JSON config; its Config class types it


class State(StrEnum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class Spec:
    name: str
    cls: type[Plugin]
    settings: Settings = field(default_factory=dict)


class UnknownPlugin(LookupError):
    pass


class PluginFailed(RuntimeError):
    pass


def discover(settings: Mapping[str, Settings], disabled: frozenset[str] = frozenset()) -> list[Spec]:
    """The plugins installed in this venv, from the ``plugd.plugins`` entry points."""
    specs = []
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        if ep.name in disabled:
            continue
        cls = ep.load()
        if not (isinstance(cls, type) and issubclass(cls, Plugin)):
            raise TypeError(f"entry point {ep.name} = {ep.value} is not a plugd.Plugin")
        specs.append(Spec(check_name(ep.name), cls, settings.get(ep.name, {})))
    return sorted(specs, key=lambda s: s.name)


@dataclass(slots=True)
class _Slot:
    spec: Spec
    state: State = State.STOPPED
    error: str = ""
    scope: anyio.CancelScope | None = None
    done: anyio.Event = field(default_factory=anyio.Event)
    lock: anyio.Lock = field(default_factory=anyio.Lock)


class Supervisor:
    """Runs each plugin in its own cancel scope, so one failure stops only it.

    A plugin that raises before it is up fails its :meth:`start` call. One
    that raises later goes to :attr:`State.FAILED` and stays there until a
    :meth:`start` or :meth:`restart`.
    """

    def __init__(
        self,
        specs: list[Spec],
        *,
        scope: dbus.Scope,
        bus_address: str | None,
        store: Store,
        authorizer: Authorizer,
        mailbox_size: int = 64,
        on_state: Callable[[str, State], None] = lambda _name, _state: None,
    ) -> None:
        self._slots = {spec.name: _Slot(spec) for spec in specs}
        self._scope = scope
        self._bus_address = bus_address
        self._store = store
        self._authorizer = authorizer
        self._mailbox_size = mailbox_size
        self._on_state = on_state
        self.hub = Hub()
        self._tg: TaskGroup | None = None
        packages = {spec.cls.__module__.partition(".")[0]: spec.name for spec in specs}
        self._packages = packages

    def owner(self, module: str) -> str | None:
        """The plugin whose top-level package holds *module*."""
        return self._packages.get(module.partition(".")[0])

    def states(self) -> list[tuple[str, State, str]]:
        return [(name, slot.state, slot.error) for name, slot in sorted(self._slots.items())]

    def _slot(self, name: str) -> _Slot:
        try:
            return self._slots[name]
        except KeyError:
            raise UnknownPlugin(name) from None

    def _set(self, slot: _Slot, state: State, error: str = "") -> None:
        slot.state = state
        slot.error = error
        log.info("plugin %s: %s%s", slot.spec.name, state, f" ({error})" if error else "")
        self._on_state(slot.spec.name, state)

    async def run(self, *, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED) -> None:
        """Start every plugin, report started, and host them until cancelled."""
        async with anyio.create_task_group() as tg:
            self._tg = tg
            for name in self._slots:
                # Logged and visible as FAILED; the others still start.
                with contextlib.suppress(PluginFailed):
                    await self.start(name)
            task_status.started()
            await anyio.sleep_forever()

    async def start(self, name: str) -> None:
        slot = self._slot(name)
        async with slot.lock:
            if slot.state in (State.RUNNING, State.STARTING):
                return
            if self._tg is None:
                raise RuntimeError("the supervisor is not running")
            slot.done = anyio.Event()
            try:
                await self._tg.start(self._host, slot)
            except Exception as exc:
                raise PluginFailed(f"{name}: {exc}") from exc

    async def stop(self, name: str) -> None:
        slot = self._slot(name)
        async with slot.lock:
            if slot.scope is None:
                return
            self._set(slot, State.STOPPING)
            slot.scope.cancel()
            await slot.done.wait()

    async def restart(self, name: str) -> None:
        await self.stop(name)
        await self.start(name)

    async def _host(self, slot: _Slot, *, task_status: TaskStatus[None]) -> None:
        spec = slot.spec
        started = False
        self._set(slot, State.STARTING)
        try:
            with anyio.CancelScope() as scope:
                slot.scope = scope
                async with dbus.connect(self._scope, self._bus_address) as bus:
                    await dbus.own(bus, bus_name(spec.name))
                    ctx = Context(
                        name=spec.name,
                        config=spec.cls.Config(**spec.settings),
                        log=logging.getLogger(f"plugd.{spec.name}"),
                        bus=bus,
                        store=self._store,
                        authorizer=self._authorizer,
                        publish=self.hub.publish,
                    )
                    plugin = spec.cls(ctx)
                    mailbox = Mailbox(self._mailbox_size)
                    self.hub.attach(spec.name, bindings(plugin), mailbox)
                    try:
                        async with anyio.create_task_group() as tg:
                            tg.start_soon(dbus.watch, bus)
                            tg.start_soon(deliver, mailbox)
                            tg.start_soon(plugin.run)
                            self._set(slot, State.RUNNING)
                            started = True
                            task_status.started()
                    finally:
                        self.hub.detach(spec.name)
                        with anyio.CancelScope(shield=True), anyio.move_on_after(STOP_GRACE) as grace:
                            await plugin.stop()
                        if grace.cancelled_caught:
                            log.warning("plugin %s: stop() took over %ss", spec.name, STOP_GRACE)
        except Exception as exc:
            log.exception("plugin %s failed", spec.name)
            self._set(slot, State.FAILED, f"{type(exc).__name__}: {exc}")
            if not started:
                raise
        else:
            if slot.state is not State.FAILED:
                self._set(slot, State.STOPPED)
        finally:
            slot.scope = None
            slot.done.set()
