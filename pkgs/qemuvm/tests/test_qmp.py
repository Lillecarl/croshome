from __future__ import annotations

import json
from typing import TYPE_CHECKING

import anyio
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream
from qemuvm import qmp

if TYPE_CHECKING:
    from pathlib import Path

    from anyio.abc import SocketStream

pytestmark = pytest.mark.anyio


async def fake_qemu(stream: SocketStream) -> None:
    """Greets, answers each command in turn, and sends one event before `quit`'s reply."""
    lines = BufferedByteReceiveStream(stream)

    async def send(message: dict[str, object]) -> None:
        await stream.send(json.dumps(message).encode() + b"\r\n")

    await send({"QMP": {"version": {}, "capabilities": []}})
    while True:
        try:
            request = json.loads(await lines.receive_until(b"\n", 65536))
        except anyio.IncompleteRead:
            return
        reply: dict[str, object] = {"id": request.get("id")}
        match request["execute"]:
            case "query-cpus-fast":
                reply["return"] = [{"cpu-index": 0, "thread-id": 42}]
            case "device_del":
                reply["error"] = {"class": "DeviceNotFound", "desc": "no such device"}
            case "quit":
                await send({"event": "SHUTDOWN", "data": {"guest": False}})
                reply["return"] = {}
                await send(reply)
                await stream.aclose()
                return
            case _:
                reply["return"] = {}
        await send(reply)


async def test_commands_events_and_close(tmp_path: Path) -> None:
    path = tmp_path / "qmp.sock"
    async with (
        await anyio.create_unix_listener(path) as listener,
        anyio.create_task_group() as tg,
    ):
        tg.start_soon(listener.serve, fake_qemu)
        async with qmp.connect(str(path)) as vm:
            assert await vm.execute("query-cpus-fast") == [
                {"cpu-index": 0, "thread-id": 42}
            ]
            with pytest.raises(qmp.QmpError) as err:
                await vm.execute("device_del", {"id": "x"})
            assert err.value.cls == "DeviceNotFound"
            assert await vm.execute("quit") == {}
            event = await vm.events.receive()
            assert event["event"] == "SHUTDOWN"
            await vm.closed.wait()
            with pytest.raises(ConnectionError):
                await vm.execute("cont")
        tg.cancel_scope.cancel()
