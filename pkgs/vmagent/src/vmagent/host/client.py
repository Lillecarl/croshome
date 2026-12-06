"""The host end of the agent's port: requests with replies, several in flight."""

from __future__ import annotations

import base64
import contextlib
import itertools
import secrets
from typing import TYPE_CHECKING, Final

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

from vmagent import protocol
from vmagent.protocol import CHUNK, MAX_LINE, Instance, Reply, Request

from . import proxy

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from anyio.abc import ByteStream
    from anyio.streams.memory import MemoryObjectSendStream

    from vmagent.protocol import Json

# The proxy's sockets (`vmagent proxy`), which any number of clients share.
SOCKETS: Final = {instance: proxy.socket_for(instance) for instance in Instance}
SOCKET: Final = SOCKETS[Instance.SYSTEM]
CALL_LIMIT: Final = 60.0
# Past an exec's own timeout, which the guest enforces.
EXEC_MARGIN: Final = 60.0


class Client:
    def __init__(self, stream: ByteStream) -> None:
        self.stream = stream
        # The port outlives a client: the guest answers a dead client's
        # request on whichever client connects next. A random start keeps
        # such a reply from matching one of this client's ids.
        self.ids = itertools.count(secrets.randbits(48))
        self.pending: dict[int, MemoryObjectSendStream[Reply]] = {}
        self.send_lock = anyio.Lock()

    async def read(self) -> None:
        lines = BufferedByteReceiveStream(self.stream)
        try:
            while True:
                reply = protocol.decode_reply(
                    await lines.receive_until(b"\n", MAX_LINE)
                )
                waiter = self.pending.pop(reply.id, None)
                if waiter is not None:
                    waiter.send_nowait(reply)
                    waiter.close()
        except anyio.EndOfStream, anyio.IncompleteRead, anyio.BrokenResourceError:
            pass
        finally:
            for waiter in self.pending.values():
                waiter.close()
            self.pending.clear()

    async def call(
        self, method: str, params: Json | None = None, *, limit: float = CALL_LIMIT
    ) -> object:
        """`limit`: a guest that reboots mid-call never answers, and nothing says
        so. A caller left waiting holds the port, which takes one client."""
        request = Request(next(self.ids), method, params or {})
        send, receive = anyio.create_memory_object_stream[Reply](1)
        self.pending[request.id] = send
        with receive, anyio.fail_after(limit):
            async with self.send_lock:
                await self.stream.send(request.encode())
            try:
                reply = await receive.receive()
            except anyio.EndOfStream:
                msg = f"the agent hung up during {method}"
                raise ConnectionError(msg) from None
        return reply.unwrap()

    async def pull(self, remote: str, local: anyio.Path) -> int:
        """Copy a guest file to `local`; its size."""
        offset = 0
        async with await anyio.open_file(local, "wb") as out:
            while True:
                answer = await self.call(
                    "read_file", {"path": remote, "offset": offset, "length": CHUNK}
                )
                if not isinstance(answer, dict):
                    msg = f"read_file answered {answer!r}"
                    raise TypeError(msg)
                data = base64.b64decode(str(answer["data"]))
                await out.write(data)
                offset += len(data)
                if not data or offset >= int(str(answer["size"])):
                    return offset

    async def push(self, local: anyio.Path, remote: str) -> int:
        data = await local.read_bytes()
        for start in range(0, max(len(data), 1), CHUNK):
            chunk = base64.b64encode(data[start : start + CHUNK]).decode()
            await self.call(
                "write_file", {"path": remote, "data": chunk, "append": start > 0}
            )
        return len(data)


@contextlib.asynccontextmanager
async def connect(path: str = SOCKET) -> AsyncIterator[Client]:
    async with await anyio.connect_unix(path) as stream:
        client = Client(stream)
        async with anyio.create_task_group() as tg:
            tg.start_soon(client.read)
            try:
                yield client
            finally:
                tg.cancel_scope.cancel()
