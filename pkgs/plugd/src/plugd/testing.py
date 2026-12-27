"""Test helpers for plugd and its plugins: a private bus and a daemon on it.

Load it from a ``conftest.py`` with ``pytest_plugins = ["plugd.testing"]``.
It needs pytest and ``dbus-daemon`` on PATH, which plugd itself does not.
"""

from __future__ import annotations

import shutil
import subprocess
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import anyio
import pytest
from dbus_fast import DBusError, Message, MessageType

from plugd.bus import Scope, connect
from plugd.daemon import Options, serve

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator
    from pathlib import Path

    from dbus_fast.aio import MessageBus

    from plugd.auth import Authorizer
    from plugd.supervisor import Spec, Supervisor

BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:path={socket}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def bus_address(tmp_path: Path) -> Iterator[str]:
    """A private dbus-daemon for one test; its address."""
    daemon = shutil.which("dbus-daemon")
    if daemon is None:
        pytest.fail("dbus-daemon is not on PATH")
    config = tmp_path / "bus.conf"
    config.write_text(BUS_CONFIG.format(socket=tmp_path / "bus.sock"))
    proc = subprocess.Popen(
        [daemon, f"--config-file={config}", "--nofork", "--nopidfile", "--print-address=1"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        if proc.stdout is None:
            raise RuntimeError("no stdout pipe")
        address = proc.stdout.readline().strip()
        if not address:
            pytest.fail(f"dbus-daemon printed no address, exit {proc.poll()}")
        yield address
    finally:
        proc.terminate()
        proc.wait(timeout=5)


@asynccontextmanager
async def daemon(
    address: str,
    state_dir: Path,
    specs: list[Spec],
    *,
    scope: Scope = Scope.SESSION,
    authorizer: Authorizer | None = None,
) -> AsyncIterator[tuple[Supervisor, MessageBus]]:
    """A plugd instance with *specs* on *address*, and a client connection."""
    options = Options(
        scope=scope,
        state_dir=state_dir,
        bus_address=address,
        flush_interval=3600,
        authorizer=authorizer,
        specs=specs,
    )
    async with anyio.create_task_group() as tg:
        supervisor = await tg.start(serve, options)
        async with connect(Scope.SESSION, address) as client:
            yield supervisor, client
        tg.cancel_scope.cancel()


async def call(
    client: MessageBus,
    destination: str,
    path: str,
    interface: str,
    member: str,
    signature: str = "",
    body: list[object] | None = None,
) -> list[object]:
    """Call a method; raise :exc:`dbus_fast.DBusError` for an error reply."""
    reply = await client.call(
        Message(
            destination=destination,
            path=path,
            interface=interface,
            member=member,
            signature=signature,
            body=body or [],
        )
    )
    if reply is None:
        raise RuntimeError("no reply")
    if reply.message_type is MessageType.ERROR:
        raise DBusError(reply.error_name or "", str(reply.body))
    return reply.body
