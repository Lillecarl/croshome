from __future__ import annotations

from typing import TYPE_CHECKING, Final, Protocol

from dbus_fast import DBusError, Variant
from dbus_fast.constants import MessageType
from dbus_fast.message import Message

if TYPE_CHECKING:
    from dbus_fast.aio import MessageBus

NOT_AUTHORIZED: Final = "dev.lillecarl.plugd.Error.NotAuthorized"

POLKIT_NAME: Final = "org.freedesktop.PolicyKit1"
POLKIT_PATH: Final = "/org/freedesktop/PolicyKit1/Authority"
POLKIT_INTERFACE: Final = "org.freedesktop.PolicyKit1.Authority"


class NotAuthorized(DBusError):
    def __init__(self, sender: str, action: str) -> None:
        super().__init__(NOT_AUTHORIZED, f"{sender} may not {action}")


class Authorizer(Protocol):
    async def require(self, sender: str, action: str) -> None:
        """Raise :exc:`NotAuthorized` unless *sender* may do *action*."""
        ...


class AllowAll:
    """The session instance: every peer on a session bus is the same user."""

    async def require(self, sender: str, action: str) -> None:
        return


class Polkit:
    """Ask polkit whether the bus peer *sender* may do *action*.

    No authentication agent runs on the phone, so the check never prompts:
    the answer is the rule's verdict for the caller as it is.
    """

    def __init__(self, bus: MessageBus) -> None:
        self._bus = bus

    async def require(self, sender: str, action: str) -> None:
        subject = ("system-bus-name", {"name": Variant("s", sender)})
        reply = await self._bus.call(
            Message(
                destination=POLKIT_NAME,
                path=POLKIT_PATH,
                interface=POLKIT_INTERFACE,
                member="CheckAuthorization",
                signature="(sa{sv})sa{ss}us",
                body=[subject, action, {}, 0, ""],
            )
        )
        if reply is None or reply.message_type is MessageType.ERROR:
            raise NotAuthorized(sender, action)
        authorized, _challenge, _details = reply.body[0]
        if not authorized:
            raise NotAuthorized(sender, action)
