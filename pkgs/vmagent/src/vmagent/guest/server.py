"""The agent's methods, and the loop that serves them over one byte stream.

Platform-neutral: the Windows port and the user-session launch come in
from outside, so the whole loop runs in tests on Linux.
"""

from __future__ import annotations

import base64
import getpass
import logging
import os
import platform
import socket
import sys
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, Protocol

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

from vmagent import protocol
from vmagent.protocol import CHUNK, MAX_LINE, Instance, RemoteError, Reply, Request

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from anyio.abc import ByteStream

    from vmagent.protocol import Json

log = logging.getLogger(__name__)

STARTED: Final = time.monotonic()
PIPE_GRACE: Final = 2.0
Session = Literal["agent", "user"]


@dataclass(frozen=True, slots=True)
class Finished:
    exit_code: int
    stdout: bytes
    stderr: bytes
    seconds: float

    def json(self) -> Json:
        return {
            "exitCode": self.exit_code,
            "stdout": self.stdout.decode("utf-8", "replace"),
            "stderr": self.stderr.decode("utf-8", "replace"),
            "seconds": round(self.seconds, 3),
        }


class UserLauncher(Protocol):
    """Runs a program in the logged-in user's desktop session (Windows)."""

    async def __call__(
        self, argv: Sequence[str], cwd: str | None, limit: float | None
    ) -> Finished: ...


async def run_here(
    argv: Sequence[str], cwd: str | None, limit: float | None
) -> Finished:
    """The program's exit, not its pipes' end: a process it leaves running
    (Steam, an uninstaller's helper) inherits the pipes and holds them open
    for as long as it lives. After the exit, output gets PIPE_GRACE more."""
    start = time.monotonic()
    out = bytearray()
    err = bytearray()
    open_pipes = [2]
    drained = anyio.Event()

    async def drain(
        stream: anyio.abc.ByteReceiveStream | None, into: bytearray
    ) -> None:
        try:
            if stream is not None:
                async for chunk in stream:
                    into.extend(chunk)
        finally:
            open_pipes[0] -= 1
            if open_pipes[0] == 0:
                drained.set()

    with anyio.fail_after(limit):
        async with (
            await anyio.open_process(list(argv), cwd=cwd) as proc,
            anyio.create_task_group() as tg,
        ):
            tg.start_soon(drain, proc.stdout, out)
            tg.start_soon(drain, proc.stderr, err)
            code = await proc.wait()
            with anyio.move_on_after(PIPE_GRACE):
                await drained.wait()
            tg.cancel_scope.cancel()
    return Finished(code, bytes(out), bytes(err), time.monotonic() - start)


def _str(params: Json, key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str):
        raise RemoteError("BadParams", f"{key} must be a string")
    return value


def _opt_str(params: Json, key: str) -> str | None:
    value = params.get(key)
    if value is not None and not isinstance(value, str):
        raise RemoteError("BadParams", f"{key} must be a string")
    return value


def _opt_float(params: Json, key: str) -> float | None:
    value = params.get(key)
    if value is not None and not isinstance(value, int | float):
        raise RemoteError("BadParams", f"{key} must be a number")
    return None if value is None else float(value)


def _int(params: Json, key: str, default: int) -> int:
    value = params.get(key, default)
    if not isinstance(value, int):
        raise RemoteError("BadParams", f"{key} must be an integer")
    return value


def _argv(params: Json) -> list[str]:
    argv = params.get("argv")
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(a, str) for a in argv)
    ):
        raise RemoteError("BadParams", "argv must be a non-empty list of strings")
    return [str(a) for a in argv]


class Agent:
    def __init__(
        self, user: UserLauncher | None = None, instance: Instance = Instance.SYSTEM
    ) -> None:
        self.user = user
        self.instance = instance
        self.methods: dict[str, Callable[[Json], Awaitable[object]]] = {
            "ping": self.ping,
            "exec": self.exec,
            "read_file": self.read_file,
            "write_file": self.write_file,
        }

    async def ping(self, params: Json) -> object:
        return {
            "version": protocol.VERSION,
            "hostname": socket.gethostname(),
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "uptime": round(time.monotonic() - STARTED, 1),
            "pid": os.getpid(),
            "instance": self.instance,
            "user": getpass.getuser(),
        }

    async def exec(self, params: Json) -> object:
        argv = _argv(params)
        cwd = _opt_str(params, "cwd")
        limit = _opt_float(params, "timeout")
        session = params.get("session", "agent")
        try:
            if session == "agent":
                return (await run_here(argv, cwd, limit)).json()
            if session == "user":
                if self.user is None:
                    raise RemoteError("Unsupported", "no user session here")
                return (await self.user(argv, cwd, limit)).json()
        except TimeoutError:
            raise RemoteError(
                "Timeout", f"{argv[0]} ran longer than {limit} s"
            ) from None
        except OSError as e:
            raise RemoteError("OSError", str(e)) from None
        raise RemoteError("BadParams", "session is agent or user")

    async def read_file(self, params: Json) -> object:
        path = anyio.Path(_str(params, "path"))
        offset = _int(params, "offset", 0)
        length = min(_int(params, "length", CHUNK), CHUNK)
        try:
            size = (await path.stat()).st_size
            async with await anyio.open_file(path, "rb") as f:
                await f.seek(offset)
                data = await f.read(length)
        except OSError as e:
            raise RemoteError("OSError", str(e)) from None
        return {"size": size, "data": base64.b64encode(data).decode()}

    async def write_file(self, params: Json) -> object:
        path = anyio.Path(_str(params, "path"))
        data = base64.b64decode(_str(params, "data"))
        append = bool(params.get("append", False))
        try:
            await path.parent.mkdir(parents=True, exist_ok=True)
            async with await anyio.open_file(path, "ab" if append else "wb") as f:
                await f.write(data)
            size = (await path.stat()).st_size
        except OSError as e:
            raise RemoteError("OSError", str(e)) from None
        return {"size": size}

    async def answer(self, request: Request) -> Reply:
        method = self.methods.get(request.method)
        if method is None:
            return Reply(request.id, error=RemoteError("NoSuchMethod", request.method))
        try:
            return Reply(request.id, result=await method(request.params))
        except RemoteError as e:
            return Reply(request.id, error=e)

    async def serve(self, stream: ByteStream) -> None:
        """Answer requests from `stream` until it ends; each request runs on its own."""
        lines = BufferedByteReceiveStream(stream)
        lock = anyio.Lock()

        async def handle(request: Request) -> None:
            reply = await self.answer(request)
            async with lock:
                await stream.send(reply.encode())

        async with anyio.create_task_group() as tg:
            while True:
                try:
                    line = await lines.receive_until(b"\n", MAX_LINE)
                except anyio.EndOfStream, anyio.IncompleteRead:
                    return
                try:
                    request = protocol.decode_request(line)
                except protocol.ProtocolError as e:
                    log.warning("dropped a line: %s", e)
                    continue
                tg.start_soon(handle, request)
