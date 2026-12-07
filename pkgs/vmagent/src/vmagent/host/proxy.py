"""Many host clients on one agent port.

QEMU's socket for a virtio-serial port takes one connection at a time, so
two `vmagent` processes used to queue behind each other, and a client killed
mid-call left its reply for the next one. The proxy holds each port's socket
for good and serves any number of clients on its own socket. It gives each
request an id unique on the port and routes the reply back by it. A client
that leaves loses its replies, and a port that drops fails every request in
flight at once.
"""

from __future__ import annotations

import contextlib
import itertools
import logging
import os
import secrets
from typing import TYPE_CHECKING, Final

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

from vmagent import protocol
from vmagent.protocol import MAX_LINE, Instance, RemoteError, Reply, Request

if TYPE_CHECKING:
    from anyio.abc import ByteStream

log = logging.getLogger(__name__)

PORTS: Final = {
    Instance.SYSTEM: "/run/qemuvm-win11/agent.sock",
    Instance.USER: "/run/qemuvm-win11/agent-user.sock",
}
# QEMU makes the port's socket at the VM's start; nothing announces it.
RETRY: Final = 2.0
# RemoteError kinds the proxy itself answers with: the guest's port is not
# connected (VM down or booting), or it dropped while a call waited.
UNAVAILABLE: Final = "Unavailable"
DISCONNECTED: Final = "Disconnected"


def socket_for(instance: Instance) -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return f"{runtime}/vmagent/{instance}.sock"


class Client:
    """One connection to the proxy."""

    def __init__(self, stream: ByteStream) -> None:
        self.stream = stream
        self.lock = anyio.Lock()

    async def send(self, reply: Reply) -> None:
        with contextlib.suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
            async with self.lock:
                await self.stream.send(reply.encode())


class Port:
    """The agent's port, shared by every client."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.stream: ByteStream | None = None
        self.lock = anyio.Lock()
        self.ids = itertools.count(secrets.randbits(48))
        # Port id -> the client and the id it asked with.
        self.pending: dict[int, tuple[Client, int]] = {}

    async def forward(self, client: Client, request: Request) -> None:
        if self.stream is None:
            await client.send(
                Reply(
                    request.id,
                    error=RemoteError(UNAVAILABLE, f"{self.path} is not connected"),
                )
            )
            return
        port_id = next(self.ids)
        self.pending[port_id] = (client, request.id)
        try:
            async with self.lock:
                await self.stream.send(
                    Request(port_id, request.method, request.params).encode()
                )
        except (anyio.BrokenResourceError, anyio.ClosedResourceError, OSError) as e:
            self.pending.pop(port_id, None)
            await client.send(Reply(request.id, error=RemoteError(UNAVAILABLE, str(e))))

    def forget(self, client: Client) -> None:
        for port_id in [i for i, (c, _) in self.pending.items() if c is client]:
            del self.pending[port_id]

    async def route(self, reply: Reply) -> None:
        asked = self.pending.pop(reply.id, None)
        if asked is None:
            return  # for a client that left
        client, client_id = asked
        await client.send(Reply(client_id, reply.result, reply.error))

    async def fail_all(self, why: str) -> None:
        pending, self.pending = self.pending, {}
        for client, client_id in pending.values():
            await client.send(Reply(client_id, error=RemoteError(DISCONNECTED, why)))

    async def run(self) -> None:
        """Forever: hold the port's socket, reconnecting when it drops."""
        while True:
            try:
                async with await anyio.connect_unix(self.path) as stream:
                    self.stream = stream
                    log.info("connected to %s", self.path)
                    lines = BufferedByteReceiveStream(stream)
                    while True:
                        line = await lines.receive_until(b"\n", MAX_LINE)
                        try:
                            reply = protocol.decode_reply(line)
                        except protocol.ProtocolError as e:
                            log.warning("%s: %s", self.path, e)
                            continue
                        await self.route(reply)
            except (
                OSError,
                anyio.EndOfStream,
                anyio.IncompleteRead,
                anyio.BrokenResourceError,
            ) as e:
                log.info("%s: %s", self.path, e)
            finally:
                self.stream = None
            await self.fail_all(f"{self.path} disconnected")
            await anyio.sleep(RETRY)

    async def serve(self, stream: ByteStream) -> None:
        client = Client(stream)
        lines = BufferedByteReceiveStream(stream)
        try:
            async with anyio.create_task_group() as tg:
                while True:
                    try:
                        line = await lines.receive_until(b"\n", MAX_LINE)
                    except (
                        anyio.EndOfStream,
                        anyio.IncompleteRead,
                        anyio.BrokenResourceError,
                    ):
                        break
                    try:
                        request = protocol.decode_request(line)
                    except protocol.ProtocolError as e:
                        log.warning("client: %s", e)
                        continue
                    # A slow send must not hold up the client's next request.
                    tg.start_soon(self.forward, client, request)
        finally:
            self.forget(client)
            await stream.aclose()


async def serve(ports: dict[str, str]) -> None:
    """Proxy socket -> port socket, for each pair, until cancelled."""
    async with anyio.create_task_group() as tg:
        for listen, path in ports.items():
            port = Port(path)
            await anyio.Path(listen).parent.mkdir(parents=True, exist_ok=True)
            await anyio.Path(listen).unlink(missing_ok=True)
            listener = await anyio.create_unix_listener(listen)
            tg.start_soon(port.run)
            tg.start_soon(listener.serve, port.serve)
