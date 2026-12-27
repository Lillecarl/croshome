from __future__ import annotations

from contextlib import asynccontextmanager
from contextvars import ContextVar
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated

from dbus_fast import BusType, MessageType, NameFlag, RequestNameReply
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import DBusSignature

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from dbus_fast.message import Message


#: The return annotation of a D-Bus method with no reply body. ``-> None``
#: fails: dbus-fast 5.2 evaluates the string ``"None"`` to a ``None`` signature.
NoReply = Annotated[None, DBusSignature("")]


class Scope(StrEnum):
    SYSTEM = "system"
    SESSION = "session"


_caller: ContextVar[str | None] = ContextVar("plugd_caller", default=None)


def caller() -> str:
    """The unique bus name of the peer whose method call is running now.

    Valid inside a method of an exported interface, sync or async.
    """
    sender = _caller.get()
    if sender is None:
        raise LookupError("plugd.caller() outside a D-Bus method call")
    return sender


def _remember_caller(msg: Message) -> None:
    # dbus-fast runs message handlers, then the method, in one synchronous
    # stack, and an async method's task copies the context at creation. So
    # the method sees this sender; the next call overwrites it.
    if msg.message_type is MessageType.METHOD_CALL:
        _caller.set(msg.sender)


class NameTaken(RuntimeError):
    pass


@asynccontextmanager
async def connect(scope: Scope, address: str | None = None) -> AsyncIterator[MessageBus]:
    """A bus connection that records each method call's sender for :func:`caller`."""
    bus_type = BusType.SYSTEM if scope is Scope.SYSTEM else BusType.SESSION
    bus = MessageBus(bus_address=address, bus_type=bus_type)
    await bus.connect()
    bus.add_message_handler(_remember_caller)
    try:
        yield bus
    finally:
        bus.disconnect()


async def own(bus: MessageBus, name: str) -> None:
    reply = await bus.request_name(name, NameFlag.DO_NOT_QUEUE)
    if reply is not RequestNameReply.PRIMARY_OWNER:
        raise NameTaken(f"{name}: {reply.name}")


class BusLost(RuntimeError):
    pass


async def watch(bus: MessageBus) -> None:
    """Return never; raise :exc:`BusLost` when the connection drops."""
    await bus.wait_for_disconnect()
    raise BusLost("the D-Bus connection closed")
