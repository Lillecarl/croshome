from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Annotated

import anyio
import pytest
from dbus_fast import DBusError, Message, MessageType, Variant
from dbus_fast.annotations import DBusSignature
from dbus_fast.service import ServiceInterface, dbus_method
from toyplugins import BrokenInit, Crash, Crashes, Echo, Tick, instances

from plugd.auth import NOT_AUTHORIZED, POLKIT_NAME, POLKIT_PATH, NotAuthorized
from plugd.bus import Scope, connect, own
from plugd.daemon import Options, serve
from plugd.manager import ERROR_FAILED, ERROR_UNKNOWN, MANAGER_INTERFACE, MANAGER_NAME, MANAGER_PATH
from plugd.plugin import bus_name, object_path
from plugd.supervisor import Spec, State

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from dbus_fast.aio import MessageBus

    from plugd.auth import Authorizer
    from plugd.supervisor import Supervisor

pytestmark = pytest.mark.anyio

ECHO_INTERFACE = "dev.lillecarl.plugd.test.Echo"


class Deny:
    async def require(self, sender: str, action: str) -> None:
        raise NotAuthorized(sender, action)


@asynccontextmanager
async def daemon(
    address: str,
    state_dir: Path,
    specs: list[Spec],
    *,
    scope: Scope = Scope.SESSION,
    authorizer: Authorizer | None = None,
) -> AsyncIterator[tuple[Supervisor, MessageBus]]:
    options = Options(
        scope=scope,
        state_dir=state_dir,
        bus_address=address,
        flush_interval=3600,
        authorizer=authorizer,
        specs=specs,
    )
    async with anyio.create_task_group() as tg:
        supervisor = await tg.start(serve, options)
        async with connect(Scope.SESSION, address) as client:
            yield supervisor, client
        tg.cancel_scope.cancel()


async def call(
    client: MessageBus,
    destination: str,
    path: str,
    interface: str,
    member: str,
    signature: str = "",
    body: list[object] | None = None,
) -> list[object]:
    reply = await client.call(
        Message(
            destination=destination,
            path=path,
            interface=interface,
            member=member,
            signature=signature,
            body=body or [],
        )
    )
    if reply is None:
        raise RuntimeError("no reply")
    if reply.message_type is MessageType.ERROR:
        raise DBusError(reply.error_name or "", str(reply.body))
    return reply.body


async def manager(client: MessageBus, member: str, *args: str) -> list[object]:
    return await call(client, MANAGER_NAME, MANAGER_PATH, MANAGER_INTERFACE, member, "s" * len(args), list(args))


async def has_owner(client: MessageBus, name: str) -> bool:
    [owned] = await call(
        client, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", "s", [name]
    )
    return bool(owned)


@asynccontextmanager
async def state_changes(client: MessageBus) -> AsyncIterator[anyio.abc.ObjectReceiveStream[tuple[str, str]]]:
    send, receive = anyio.create_memory_object_stream[tuple[str, str]](64)
    await call(
        client,
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "AddMatch",
        "s",
        [f"type='signal',interface='{MANAGER_INTERFACE}',member='StateChanged'"],
    )

    def handler(msg: Message) -> None:
        if msg.message_type is MessageType.SIGNAL and msg.member == "StateChanged":
            send.send_nowait((msg.body[0], msg.body[1]))

    client.add_message_handler(handler)
    try:
        yield receive
    finally:
        client.remove_message_handler(handler)


async def wait_for_state(changes: anyio.abc.ObjectReceiveStream[tuple[str, str]], name: str, state: State) -> None:
    with anyio.fail_after(5):
        async for changed in changes:
            if changed == (name, state.value):
                return


async def test_a_method_sees_its_caller_and_the_plugin_config(bus_address: str, tmp_path: Path) -> None:
    specs = [Spec("echo", Echo, {"prefix": "> "})]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        echo = (bus_name("echo"), object_path("echo"), ECHO_INTERFACE)
        assert await call(client, *echo, "Echo", "s", ["hi"]) == ["> hi"]
        assert await call(client, *echo, "WhoAmI") == [client.unique_name]


async def test_a_hook_gets_a_published_event(bus_address: str, tmp_path: Path) -> None:
    async with daemon(bus_address, tmp_path, [Spec("echo", Echo)]) as (sup, _client):
        echo = instances["echo"]
        assert isinstance(echo, Echo)
        assert sup.hub.publish(Tick(1)) == 1
        with anyio.fail_after(5):
            await echo.got_tick.wait()
        assert echo.ticks == [1]


async def test_stop_releases_the_bus_name_and_calls_stop(bus_address: str, tmp_path: Path) -> None:
    async with daemon(bus_address, tmp_path, [Spec("echo", Echo)]) as (_sup, client):
        echo = instances["echo"]
        assert isinstance(echo, Echo)
        assert await has_owner(client, bus_name("echo"))
        await manager(client, "Stop", "echo")
        assert echo.stopped
        assert not await has_owner(client, bus_name("echo"))
        [rows] = await manager(client, "List")
        assert [list(row) for row in rows] == [["echo", "stopped", ""]]


async def test_restart_makes_a_new_instance(bus_address: str, tmp_path: Path) -> None:
    async with daemon(bus_address, tmp_path, [Spec("echo", Echo)]) as (_sup, client):
        echo = (bus_name("echo"), object_path("echo"), ECHO_INTERFACE)
        [before] = await call(client, *echo, "Instance")
        await manager(client, "Restart", "echo")
        [after] = await call(client, *echo, "Instance")
        assert before != after


async def test_a_failing_hook_fails_only_its_plugin(bus_address: str, tmp_path: Path) -> None:
    specs = [Spec("echo", Echo), Spec("crashes", Crashes)]
    async with daemon(bus_address, tmp_path, specs) as (sup, client), state_changes(client) as changes:
        sup.hub.publish(Crash())
        await wait_for_state(changes, "crashes", State.FAILED)
        assert not await has_owner(client, bus_name("crashes"))
        echo = (bus_name("echo"), object_path("echo"), ECHO_INTERFACE)
        assert await call(client, *echo, "Echo", "s", ["still"]) == ["still"]
        await manager(client, "Start", "crashes")
        assert await has_owner(client, bus_name("crashes"))


async def test_a_plugin_that_cannot_start_is_failed_and_says_why(bus_address: str, tmp_path: Path) -> None:
    specs = [Spec("broken", BrokenInit), Spec("echo", Echo)]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        [rows] = await manager(client, "List")
        assert [list(row) for row in rows] == [
            ["broken", "failed", "ValueError: cannot start"],
            ["echo", "running", ""],
        ]
        with pytest.raises(DBusError) as error:
            await manager(client, "Start", "broken")
        assert error.value.type == ERROR_FAILED


async def test_an_unknown_plugin_is_an_error(bus_address: str, tmp_path: Path) -> None:
    async with daemon(bus_address, tmp_path, []) as (_sup, client):
        with pytest.raises(DBusError) as error:
            await manager(client, "Stop", "nope")
        assert error.value.type == ERROR_UNKNOWN


async def test_a_denied_caller_changes_nothing(bus_address: str, tmp_path: Path) -> None:
    async with daemon(bus_address, tmp_path, [Spec("echo", Echo)], authorizer=Deny()) as (_sup, client):
        with pytest.raises(DBusError) as error:
            await manager(client, "Stop", "echo")
        assert error.value.type == NOT_AUTHORIZED
        assert await has_owner(client, bus_name("echo"))


class FakePolkit(ServiceInterface):
    """Authorizes one bus name and nobody else."""

    def __init__(self) -> None:
        super().__init__("org.freedesktop.PolicyKit1.Authority")
        self.allowed = ""
        self.actions: list[str] = []

    @dbus_method(name="CheckAuthorization")
    def check_authorization(
        self,
        subject: Annotated[list[object], DBusSignature("(sa{sv})")],
        action: Annotated[str, DBusSignature("s")],
        details: Annotated[dict[str, str], DBusSignature("a{ss}")],
        flags: Annotated[int, DBusSignature("u")],
        cancellation: Annotated[str, DBusSignature("s")],
    ) -> Annotated[list[object], DBusSignature("(bba{ss})")]:
        kind, fields = subject
        name = fields["name"]
        assert kind == "system-bus-name"
        assert isinstance(name, Variant)
        self.actions.append(action)
        return [name.value == self.allowed, False, {}]


async def test_the_system_instance_asks_polkit(bus_address: str, tmp_path: Path) -> None:
    polkit = FakePolkit()
    async with connect(Scope.SESSION, bus_address) as polkit_bus:
        polkit_bus.export(POLKIT_PATH, polkit)
        await own(polkit_bus, POLKIT_NAME)
        async with daemon(bus_address, tmp_path, [Spec("echo", Echo)], scope=Scope.SYSTEM) as (_sup, client):
            with pytest.raises(DBusError) as error:
                await manager(client, "Stop", "echo")
            assert error.value.type == NOT_AUTHORIZED
            polkit.allowed = client.unique_name or ""
            await manager(client, "Stop", "echo")
            assert not await has_owner(client, bus_name("echo"))
            assert polkit.actions == ["dev.lillecarl.plugd.manage"] * 2
