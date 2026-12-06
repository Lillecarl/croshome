from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from vmagent.guest.server import Agent
from vmagent.host import client, proxy
from vmagent.protocol import RemoteError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from vmagent.protocol import Json

pytestmark = pytest.mark.anyio


def guest(release: anyio.Event) -> Agent:
    agent = Agent()

    async def slow(params: Json) -> object:
        await release.wait()
        return "slow"

    agent.methods["slow"] = slow
    return agent


@pytest.fixture
async def setup(
    tmp_path: Path,
) -> AsyncIterator[tuple[str, anyio.Event, anyio.abc.TaskGroup]]:
    port_path = str(tmp_path / "port.sock")
    proxy_path = str(tmp_path / "proxy.sock")
    release = anyio.Event()
    monkey = pytest.MonkeyPatch()
    monkey.setattr(proxy, "RETRY", 0.01)
    async with anyio.create_task_group() as tg:
        port = await anyio.create_unix_listener(port_path)
        serving = anyio.CancelScope()

        async def serve_port() -> None:
            with serving:
                await port.serve(guest(release).serve)

        tg.start_soon(serve_port)
        tg.start_soon(proxy.serve, {proxy_path: port_path})
        with anyio.fail_after(5):
            while not await anyio.Path(proxy_path).exists():  # noqa: ASYNC110 — the socket file is the sign
                await anyio.sleep(0.01)
        yield proxy_path, release, tg
        release.set()
        tg.cancel_scope.cancel()
    monkey.undo()


async def test_clients_share_the_port(setup: tuple[str, anyio.Event, object]) -> None:
    path, release, _ = setup
    async with client.connect(path) as a, client.connect(path) as b:
        result: list[object] = []
        async with anyio.create_task_group() as tg:

            async def slow() -> None:
                result.append(await a.call("slow", limit=5))

            tg.start_soon(slow)
            # Answers while a's call is still in flight.
            ping = await b.call("ping", limit=5)
            assert isinstance(ping, dict)
            assert result == []
            release.set()
        assert result == ["slow"]


async def test_a_client_that_leaves_does_not_disturb_another(
    setup: tuple[str, anyio.Event, object],
) -> None:
    path, release, _ = setup
    async with client.connect(path) as a, client.connect(path) as b:
        with anyio.move_on_after(0.1):
            await a.call("slow", limit=5)
        release.set()
        assert isinstance(await b.call("ping", limit=5), dict)


async def test_calls_to_a_missing_port_fail_fast(tmp_path: Path) -> None:
    proxy_path = str(tmp_path / "proxy.sock")
    async with anyio.create_task_group() as tg:
        tg.start_soon(proxy.serve, {proxy_path: str(tmp_path / "absent.sock")})
        with anyio.fail_after(5):
            while not await anyio.Path(proxy_path).exists():  # noqa: ASYNC110 — the socket file is the sign
                await anyio.sleep(0.01)
        async with client.connect(proxy_path) as c:
            with pytest.raises(RemoteError, match="Unavailable"):
                await c.call("ping", limit=5)
        tg.cancel_scope.cancel()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
