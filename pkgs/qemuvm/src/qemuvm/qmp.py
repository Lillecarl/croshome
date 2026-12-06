"""A QMP client on anyio: commands with replies, and the event stream."""

from __future__ import annotations

import contextlib
import itertools
import json
import math
from typing import TYPE_CHECKING, Final

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from anyio.abc import ByteStream
    from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream

# query-qmp-schema answers about 200 KiB on QEMU 11.
MAX_LINE: Final = 16 * 1024 * 1024

# A QMP message: JSON with no fixed shape across commands.
type Json = dict[str, object]


class QmpError(Exception):
    """QEMU answered a command with an error."""

    def __init__(self, command: str, error: Json) -> None:
        self.cls = str(error.get("class", ""))
        self.desc = str(error.get("desc", ""))
        super().__init__(f"{command}: {self.cls}: {self.desc}")


class Qmp:
    def __init__(self, stream: ByteStream) -> None:
        self.stream = stream
        self.lines = BufferedByteReceiveStream(stream)
        self.ids = itertools.count()
        self.pending: dict[int, MemoryObjectSendStream[Json]] = {}
        self.send_lock = anyio.Lock()
        self.event_send: MemoryObjectSendStream[Json]
        self.events: MemoryObjectReceiveStream[Json]
        self.event_send, self.events = anyio.create_memory_object_stream[Json](math.inf)
        self.closed = anyio.Event()

    async def receive(self) -> Json:
        line = await self.lines.receive_until(b"\n", MAX_LINE)
        message = json.loads(line)
        if not isinstance(message, dict):
            msg = f"QMP sent a non-object: {line!r}"
            raise TypeError(msg)
        return message

    async def send(self, message: Json) -> None:
        async with self.send_lock:
            await self.stream.send(json.dumps(message).encode() + b"\n")

    async def handshake(self) -> None:
        greeting = await self.receive()
        if "QMP" not in greeting:
            msg = f"not a QMP greeting: {greeting}"
            raise ConnectionError(msg)
        await self.send({"execute": "qmp_capabilities"})
        reply = await self.receive()
        if "return" not in reply:
            raise QmpError("qmp_capabilities", _error(reply))

    async def read(self) -> None:
        """Hand each reply to its command and each event to `events`, until QEMU hangs up."""
        try:
            while True:
                message = await self.receive()
                if "event" in message:
                    self.event_send.send_nowait(message)
                    continue
                waiter = self.pending.pop(_id(message), None)
                if waiter is not None:
                    waiter.send_nowait(message)
                    waiter.close()
        except anyio.EndOfStream, anyio.IncompleteRead, anyio.BrokenResourceError:
            pass
        finally:
            self.closed.set()
            self.event_send.close()
            for waiter in self.pending.values():
                waiter.close()
            self.pending.clear()

    async def execute(self, command: str, arguments: Json | None = None) -> object:
        """The command's `return`. Raises QmpError, or ConnectionError once QEMU is gone."""
        if self.closed.is_set():
            msg = "QMP connection closed"
            raise ConnectionError(msg)
        request_id = next(self.ids)
        send, receive = anyio.create_memory_object_stream[Json](1)
        self.pending[request_id] = send
        message: Json = {"execute": command, "id": request_id}
        if arguments is not None:
            message["arguments"] = arguments
        with receive:
            await self.send(message)
            try:
                reply = await receive.receive()
            except anyio.EndOfStream:
                msg = f"QMP connection closed during {command}"
                raise ConnectionError(msg) from None
        if "error" in reply:
            raise QmpError(command, _error(reply))
        return reply.get("return")


@contextlib.asynccontextmanager
async def connect(path: str) -> AsyncIterator[Qmp]:
    async with await anyio.connect_unix(path) as stream:
        qmp = Qmp(stream)
        await qmp.handshake()
        async with anyio.create_task_group() as tg:
            tg.start_soon(qmp.read)
            try:
                yield qmp
            finally:
                tg.cancel_scope.cancel()


def _id(message: Json) -> int:
    value = message.get("id")
    return value if isinstance(value, int) else -1


def _error(message: Json) -> Json:
    error = message.get("error")
    return error if isinstance(error, dict) else {}
