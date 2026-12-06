from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import anyio
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream
from vmagent import protocol
from vmagent.guest.server import Agent, Finished
from vmagent.host import client
from vmagent.protocol import RemoteError, Reply, Request

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence
    from pathlib import Path

    from vmagent.protocol import Json

pytestmark = pytest.mark.anyio


def test_round_trip() -> None:
    request = Request(7, "exec", {"argv": ["a"]})
    assert protocol.decode_request(request.encode()) == request
    error = protocol.decode_reply(
        Reply(7, error=RemoteError("Timeout", "slow")).encode()
    )
    assert error.error is not None
    assert (error.error.kind, error.error.message) == ("Timeout", "slow")
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_request(b"[1]\n")


async def fake_user(
    argv: Sequence[str], cwd: str | None, limit: float | None
) -> Finished:
    return Finished(0, f"user ran {argv[0]}".encode(), b"", 0.0)


@pytest.fixture
async def agent(tmp_path: Path) -> AsyncIterator[client.Client]:
    path = tmp_path / "agent.sock"
    async with (
        await anyio.create_unix_listener(path) as listener,
        anyio.create_task_group() as tg,
    ):
        tg.start_soon(listener.serve, Agent(user=fake_user).serve)
        async with client.connect(str(path)) as c:
            yield c
        tg.cancel_scope.cancel()


async def test_ping(agent: client.Client) -> None:
    answer = await agent.call("ping")
    assert isinstance(answer, dict)
    assert answer["version"] == protocol.VERSION


async def test_exec_in_both_sessions(agent: client.Client) -> None:
    code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
    here = await agent.call("exec", {"argv": [sys.executable, "-c", code]})
    assert isinstance(here, dict)
    assert (here["exitCode"], here["stdout"], here["stderr"]) == (3, "out\n", "err\n")
    user = await agent.call("exec", {"argv": ["cinebench"], "session": "user"})
    assert isinstance(user, dict)
    assert user["stdout"] == "user ran cinebench"


async def test_exec_ends_when_the_program_exits(agent: client.Client) -> None:
    """A child left running holds the pipes, as Steam or an uninstaller does."""
    code = (
        "import subprocess, sys; "
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)']); "
        "print('parent')"
    )
    with anyio.fail_after(10):
        answer = await agent.call("exec", {"argv": [sys.executable, "-c", code]})
    assert isinstance(answer, dict)
    assert answer["exitCode"] == 0
    assert "parent" in str(answer["stdout"])


async def test_exec_timeout_and_bad_params(agent: client.Client) -> None:
    argv = [sys.executable, "-c", "import time; time.sleep(30)"]
    with pytest.raises(RemoteError) as slow:
        await agent.call("exec", {"argv": argv, "timeout": 0.2})
    assert slow.value.kind == "Timeout"
    with pytest.raises(RemoteError) as bad:
        await agent.call("exec", {"argv": []})
    assert bad.value.kind == "BadParams"
    with pytest.raises(RemoteError) as none:
        await agent.call("reboot")
    assert none.value.kind == "NoSuchMethod"


async def test_push_and_pull(agent: client.Client, tmp_path: Path) -> None:
    source = anyio.Path(tmp_path / "in.bin")
    payload = bytes(range(256)) * 9000  # more than one chunk
    await source.write_bytes(payload)
    remote = str(tmp_path / "guest" / "copy.bin")
    assert await agent.push(source, remote) == len(payload)
    back = anyio.Path(tmp_path / "out.bin")
    assert await agent.pull(remote, back) == len(payload)
    assert await back.read_bytes() == payload


async def test_requests_run_concurrently(agent: client.Client) -> None:
    slow: Json = {"argv": [sys.executable, "-c", "import time; time.sleep(0.5)"]}
    with anyio.fail_after(5):
        async with anyio.create_task_group() as tg:
            tg.start_soon(agent.call, "exec", slow)
            with anyio.fail_after(0.4):
                await agent.call("ping")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_a_dead_clients_reply_is_ignored(tmp_path: Path) -> None:
    """The guest answers a killed client's request 1 on the next client."""
    path = tmp_path / "stale.sock"

    async def stale_then_fresh(stream: anyio.abc.SocketStream) -> None:
        lines = BufferedByteReceiveStream(stream)
        request = protocol.decode_request(await lines.receive_until(b"\n", 4096))
        await stream.send(Reply(1, result="stale").encode())
        await stream.send(Reply(request.id, result="fresh").encode())

    async with (
        await anyio.create_unix_listener(path) as listener,
        anyio.create_task_group() as tg,
    ):
        tg.start_soon(listener.serve, stale_then_fresh)
        async with client.connect(str(path)) as c:
            assert await c.call("ping", limit=5) == "fresh"
        tg.cancel_scope.cancel()


async def test_silent_guest_times_out(tmp_path: Path) -> None:
    """A guest that reboots mid-call never answers; the call must give up."""
    path = tmp_path / "mute.sock"

    async def swallow(stream: anyio.abc.SocketStream) -> None:
        async for _ in stream:
            pass

    async with (
        await anyio.create_unix_listener(path) as listener,
        anyio.create_task_group() as tg,
    ):
        tg.start_soon(listener.serve, swallow)
        async with client.connect(str(path)) as c:
            with pytest.raises(TimeoutError):
                await c.call("ping", limit=0.2)
        tg.cancel_scope.cancel()
