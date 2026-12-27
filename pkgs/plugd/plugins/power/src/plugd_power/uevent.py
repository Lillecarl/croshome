"""Kernel uevents from the netlink multicast group, the same stream udev reads."""

from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import anyio

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

NETLINK_KOBJECT_UEVENT: Final = 15
KERNEL_GROUP: Final = 1
RECEIVE_SIZE: Final = 16384


@dataclass(frozen=True, slots=True)
class Uevent:
    action: str
    devpath: str
    properties: Mapping[str, str]

    @property
    def subsystem(self) -> str:
        return self.properties.get("SUBSYSTEM", "")


def parse(data: bytes) -> Uevent | None:
    """One kernel message: ``ACTION@DEVPATH`` then ``KEY=VALUE`` fields, NUL-separated.

    udev's rebroadcasts on group 2 start with ``libudev``; they are not kernel
    messages and give ``None``.
    """
    fields = data.decode("utf-8", "replace").split("\0")
    head, _, devpath = fields[0].partition("@")
    if not devpath:
        return None
    properties = dict(field.split("=", 1) for field in fields[1:] if "=" in field)
    return Uevent(properties.get("ACTION", head), properties.get("DEVPATH", devpath), properties)


async def listen(subsystem: str) -> AsyncIterator[Uevent]:
    """Every kernel uevent of *subsystem*, as it arrives."""
    sock = socket.socket(
        socket.AF_NETLINK,
        socket.SOCK_DGRAM | socket.SOCK_CLOEXEC | socket.SOCK_NONBLOCK,
        NETLINK_KOBJECT_UEVENT,
    )
    with sock:
        sock.bind((0, KERNEL_GROUP))
        while True:
            await anyio.wait_readable(sock)
            try:
                data = sock.recv(RECEIVE_SIZE)
            except BlockingIOError:
                continue
            event = parse(data)
            if event is not None and event.subsystem == subsystem:
                yield event
