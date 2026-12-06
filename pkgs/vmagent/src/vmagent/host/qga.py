"""qemu-guest-agent, for what the agent cannot do for itself: being installed."""

from __future__ import annotations

import base64
import contextlib
import json
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from anyio.abc import ByteStream

SOCKET: Final = "/run/qemuvm-win11/qga.sock"
CHUNK: Final = 1024 * 1024
MAX_LINE: Final = 16 * 1024 * 1024
# guest-exec-status is the only way to learn that a program ended.
EXEC_POLL: Final = 0.2

# A qga reply: JSON with no fixed shape across commands.
type Json = dict[str, object]


class QgaError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Exited:
    code: int
    stdout: bytes
    stderr: bytes


class Qga:
    """qga answers without ids, so one command at a time."""

    def __init__(self, stream: ByteStream) -> None:
        self.stream = stream
        self.lines = BufferedByteReceiveStream(stream)
        self.lock = anyio.Lock()

    async def receive(self) -> Json:
        message = json.loads(await self.lines.receive_until(b"\n", MAX_LINE))
        if not isinstance(message, dict):
            msg = f"qga sent {message!r}"
            raise QgaError(msg)
        return message

    async def sync(self) -> None:
        """Skip what a previous client left unread."""
        token = secrets.randbelow(2**31)
        await self.stream.send(
            json.dumps({"execute": "guest-sync", "arguments": {"id": token}}).encode()
            + b"\n"
        )
        while (await self.receive()).get("return") != token:
            pass

    async def execute(self, command: str, arguments: Json | None = None) -> object:
        message: Json = {"execute": command}
        if arguments is not None:
            message["arguments"] = arguments
        async with self.lock:
            await self.stream.send(json.dumps(message).encode() + b"\n")
            reply = await self.receive()
        if "error" in reply:
            msg = f"{command}: {reply['error']}"
            raise QgaError(msg)
        return reply.get("return")

    async def run(self, argv: Sequence[str]) -> Exited:
        started = await self.execute(
            "guest-exec",
            {"path": argv[0], "arg": list(argv[1:]), "capture-output": True},
        )
        if not isinstance(started, dict):
            msg = f"guest-exec answered {started!r}"
            raise QgaError(msg)
        while True:
            status = await self.execute("guest-exec-status", {"pid": started["pid"]})
            if isinstance(status, dict) and status.get("exited"):
                return Exited(
                    int(str(status.get("exitcode", -1))),
                    base64.b64decode(str(status.get("out-data", ""))),
                    base64.b64decode(str(status.get("err-data", ""))),
                )
            await anyio.sleep(EXEC_POLL)

    async def write_file(self, path: str, data: bytes) -> None:
        handle = await self.execute("guest-file-open", {"path": path, "mode": "wb"})
        try:
            for start in range(0, len(data), CHUNK):
                chunk = base64.b64encode(data[start : start + CHUNK]).decode()
                await self.execute(
                    "guest-file-write", {"handle": handle, "buf-b64": chunk}
                )
        finally:
            await self.execute("guest-file-close", {"handle": handle})


@contextlib.asynccontextmanager
async def connect(path: str = SOCKET) -> AsyncIterator[Qga]:
    async with await anyio.connect_unix(path) as stream:
        qga = Qga(stream)
        await qga.sync()
        yield qga
