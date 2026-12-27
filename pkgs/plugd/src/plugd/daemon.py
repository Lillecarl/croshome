from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

import anyio

from plugd import bus as dbus
from plugd.auth import AllowAll, Authorizer, Polkit
from plugd.manager import MANAGER_NAME, MANAGER_PATH, Manager
from plugd.notify import notify
from plugd.store import Store
from plugd.supervisor import Spec, State, Supervisor
from plugd.watchdog import LoopWatchdog

if TYPE_CHECKING:
    from pathlib import Path

    from anyio.abc import TaskStatus
    from dbus_fast.aio import MessageBus


#: Seconds between the store's writes: each wakes the CPU and the flash.
FLUSH_INTERVAL: Final = 300.0


@dataclass(frozen=True, slots=True)
class Options:
    scope: dbus.Scope
    state_dir: Path
    bus_address: str | None = None
    flush_interval: float = FLUSH_INTERVAL
    authorizer: Authorizer | None = None
    specs: list[Spec] = field(default_factory=list)


def _authorizer(options: Options, bus: MessageBus) -> Authorizer:
    if options.authorizer is not None:
        return options.authorizer
    return Polkit(bus) if options.scope is dbus.Scope.SYSTEM else AllowAll()


async def serve(options: Options, *, task_status: TaskStatus[Supervisor] = anyio.TASK_STATUS_IGNORED) -> None:
    """Run one plugd instance until its bus connection drops or the caller cancels it."""
    store = Store(options.state_dir / "plugd.sqlite", flush_interval=options.flush_interval)
    async with anyio.create_task_group() as tg:
        await tg.start(store.run)
        async with dbus.connect(options.scope, options.bus_address) as bus:
            authorizer = _authorizer(options, bus)
            manager: Manager | None = None

            def changed(name: str, state: State) -> None:
                if manager is not None:
                    manager.state_changed(name, state)

            supervisor = Supervisor(
                options.specs,
                scope=options.scope,
                bus_address=options.bus_address,
                store=store,
                authorizer=authorizer,
                on_state=changed,
            )
            manager = Manager(supervisor, authorizer)
            bus.export(MANAGER_PATH, manager)
            await dbus.own(bus, MANAGER_NAME)
            tg.start_soon(LoopWatchdog(supervisor.owner).run)
            await tg.start(supervisor.run)
            notify("READY=1")
            task_status.started(supervisor)
            await dbus.watch(bus)
