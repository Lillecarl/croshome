from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Final

from dbus_fast import DBusError
from dbus_fast.annotations import DBusSignature, DBusStr
from dbus_fast.service import ServiceInterface, dbus_method, dbus_signal

from plugd.bus import NoReply, caller
from plugd.plugin import BUS_NAME_PREFIX, OBJECT_PATH_PREFIX
from plugd.supervisor import PluginFailed, State, UnknownPlugin

if TYPE_CHECKING:
    from plugd.auth import Authorizer
    from plugd.supervisor import Supervisor

MANAGER_NAME: Final = BUS_NAME_PREFIX
MANAGER_PATH: Final = OBJECT_PATH_PREFIX
MANAGER_INTERFACE: Final = f"{BUS_NAME_PREFIX}.Manager1"
MANAGE_ACTION: Final = f"{BUS_NAME_PREFIX}.manage"

ERROR_UNKNOWN: Final = f"{BUS_NAME_PREFIX}.Error.UnknownPlugin"
ERROR_FAILED: Final = f"{BUS_NAME_PREFIX}.Error.StartFailed"

# A plain alias, not a ``type`` statement: dbus-fast unwraps Annotated, not TypeAliasType.
PluginRows = Annotated[list[list[str]], DBusSignature("a(sss)")]


class Manager(ServiceInterface):
    """``dev.lillecarl.plugd.Manager1``: list the plugins, start, stop and restart them."""

    def __init__(self, supervisor: Supervisor, authorizer: Authorizer) -> None:
        super().__init__(MANAGER_INTERFACE)
        self._supervisor = supervisor
        self._authorizer = authorizer

    async def _control(self, verb: str, name: str) -> None:
        await self._authorizer.require(caller(), MANAGE_ACTION)
        action = {
            "start": self._supervisor.start,
            "stop": self._supervisor.stop,
            "restart": self._supervisor.restart,
        }[verb]
        try:
            await action(name)
        except UnknownPlugin:
            raise DBusError(ERROR_UNKNOWN, f"no plugin {name!r}") from None
        except PluginFailed as exc:
            raise DBusError(ERROR_FAILED, str(exc)) from None

    @dbus_method(name="List")
    def list_plugins(self) -> PluginRows:
        return [[name, state.value, error] for name, state, error in self._supervisor.states()]

    @dbus_method(name="Start")
    async def start(self, name: DBusStr) -> NoReply:
        await self._control("start", name)

    @dbus_method(name="Stop")
    async def stop(self, name: DBusStr) -> NoReply:
        await self._control("stop", name)

    @dbus_method(name="Restart")
    async def restart(self, name: DBusStr) -> NoReply:
        await self._control("restart", name)

    @dbus_signal(name="StateChanged")
    def state_changed(self, name: str, state: State) -> Annotated[list[str], DBusSignature("ss")]:
        return [name, state.value]
