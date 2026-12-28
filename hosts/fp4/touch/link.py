"""The FP4's root shell: adb over USB, or asyncssh over the network.

PHONE_SSH=user@host selects SSH; the user needs passwordless sudo, because adb
shell runs as root. PHONE_SSH_JUMP=host[,host...] reaches the phone through
jump hosts, as asyncssh's `tunnel` (ssh -J) takes them; ~/.ssh/config applies.
"""

from __future__ import annotations

import os
import shlex
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

import anyio
import asyncssh
from anyio.streams.text import TextReceiveStream

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from types import TracebackType


@dataclass(frozen=True, slots=True)
class Ran:
    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def text(self) -> str:
        return self.stdout.decode(errors="replace")


class PhoneError(RuntimeError):
    pass


class Phone:
    """One connection for every command of a run."""

    def __init__(self) -> None:
        self._ssh = os.environ.get("PHONE_SSH")
        self._jump = os.environ.get("PHONE_SSH_JUMP") or ()
        self._stack = AsyncExitStack()
        self._conn: asyncssh.SSHClientConnection | None = None

    async def __aenter__(self) -> Self:
        if self._ssh:
            # connect() takes the user apart from the host; only `tunnel` parses user@host.
            user, _, host = self._ssh.rpartition("@")
            self._conn = await self._stack.enter_async_context(
                await asyncssh.connect(host, username=user or (), tunnel=self._jump)
            )
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        await self._stack.aclose()

    async def run(
        self, command: str, *, data: bytes | None = None, check: bool = True
    ) -> Ran:
        if self._conn is not None:
            done = await self._conn.run(
                "sudo -n sh -c " + shlex.quote(command), input=data, encoding=None
            )
            # encoding=None makes both bytes; asyncssh types them bytes | str.
            out, err = done.stdout or b"", done.stderr or b""
            if isinstance(out, str) or isinstance(err, str):
                raise PhoneError("asyncssh returned text for a bytes session")
            ran = Ran(done.returncode if done.returncode is not None else -1, out, err)
        else:
            done = await anyio.run_process(
                ["adb", "shell", command], input=data, check=False
            )
            ran = Ran(done.returncode, done.stdout, done.stderr)
        if check and ran.returncode != 0:
            raise PhoneError(
                f"{command!r} exited {ran.returncode}: {ran.stderr.decode(errors='replace').strip()}"
            )
        return ran

    @asynccontextmanager
    async def stream(self, command: str) -> AsyncIterator[AsyncIterator[str]]:
        """A long-running command's output lines, until the block exits.

        On a pty, so the command gets SIGHUP when the block exits or the link
        drops: nothing it holds outlives the caller.
        """
        if self._conn is not None:
            async with self._conn.create_process(
                "sudo -n sh -c " + shlex.quote(command), term_type="dumb"
            ) as process:
                yield (str(line) async for line in process.stdout)
            return
        async with await anyio.open_process(["adb", "shell", "-t", command]) as process:
            if process.stdout is None:
                raise PhoneError("adb shell gave no stdout")
            yield (line async for line in TextReceiveStream(process.stdout))
            process.terminate()

    async def text(self, command: str, *, check: bool = True) -> str:
        return (await self.run(command, check=check)).text

    async def push(self, data: bytes, path: str) -> None:
        if self._conn is not None:
            await self.run(f"cat > {shlex.quote(path)}", data=data)
            return
        with tempfile.NamedTemporaryFile() as file:
            file.write(data)
            file.flush()
            await anyio.run_process(["adb", "push", file.name, path])

    async def pull(self, path: str) -> bytes:
        if self._conn is not None:
            return (await self.run(f"cat {shlex.quote(path)}")).stdout
        return (
            await anyio.run_process(["adb", "exec-out", f"cat {shlex.quote(path)}"])
        ).stdout
