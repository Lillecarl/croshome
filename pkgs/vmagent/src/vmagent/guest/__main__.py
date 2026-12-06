"""The guest agent: serve a virtio-serial port, for as long as Windows runs.

Two instances, each on its own port: `system` runs as SYSTEM from boot and
can start programs on the user's desktop; `user` runs as the logged-in user
from logon, so everything it starts is that user's.
"""

from __future__ import annotations

import argparse
import logging
import os
from dataclasses import asdict
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

import anyio
import anyio.to_thread

from vmagent.protocol import Instance, RemoteError

from . import desktop, nvml, windows
from .server import Agent, run_here

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from vmagent.protocol import Json

# The port appears when the driver loads, and nothing announces that.
REOPEN: Final = 2

log = logging.getLogger("vmagent")


class Port(StrEnum):
    SYSTEM = "org.lillecarl.agent"
    USER = "org.lillecarl.agent.user"
    # Its own port: a port takes one host client, and the host's metrics
    # reader stays connected.
    METRICS = "org.lillecarl.metrics"


class Gpu:
    """The `gpu` method. NVML opens on the first call, so a VM without the
    driver fails only that call."""

    def __init__(self) -> None:
        self.nvml: nvml.Nvml | None = None

    async def sample(self, params: Json) -> object:
        try:
            if self.nvml is None:
                self.nvml = await anyio.to_thread.run_sync(nvml.Nvml)
            return asdict(await anyio.to_thread.run_sync(self.nvml.sample))
        except (OSError, nvml.NvmlError) as e:
            raise RemoteError("Nvml", str(e)) from None


def log_file(instance: Instance) -> Path:
    # The user instance cannot write where SYSTEM made the directory.
    if instance is Instance.USER:
        base = os.environ.get("LOCALAPPDATA", str(Path.home()))
    else:
        base = os.environ.get("PROGRAMDATA", "C:\\ProgramData")
    return Path(base) / "vmagent" / f"agent-{instance}.log"


class Desktop:
    """screenshot, click, key and type, on the user's desktop."""

    def __init__(self) -> None:
        base = os.environ.get("LOCALAPPDATA", str(Path.home()))
        self.shot = Path(base) / "vmagent" / "screen.bmp"

    def methods(self) -> dict[str, Callable[[Json], Awaitable[object]]]:
        return {
            "screenshot": self.screenshot,
            "click": self.click,
            "key": self.key,
            "type": self.type,
        }

    async def screenshot(self, params: Json) -> object:
        scale = params.get("scale", 2)
        if not isinstance(scale, int) or scale < 1:
            raise RemoteError("BadParams", "scale is a whole number from 1")
        return await anyio.to_thread.run_sync(desktop.capture, self.shot, scale)

    async def click(self, params: Json) -> object:
        x, y, scale = params.get("x"), params.get("y"), params.get("scale", 1)
        if not (isinstance(x, int) and isinstance(y, int) and isinstance(scale, int)):
            raise RemoteError("BadParams", "x, y and scale are whole numbers")
        right = params.get("right") is True
        await anyio.to_thread.run_sync(
            lambda: desktop.click(x, y, scale=scale, right=right)
        )
        return {}

    async def key(self, params: Json) -> object:
        keys = params.get("keys")
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            raise RemoteError("BadParams", "keys is a list of key names")
        await anyio.to_thread.run_sync(desktop.press, [str(k) for k in keys])
        return {}

    async def type(self, params: Json) -> object:
        text = params.get("text")
        if not isinstance(text, str):
            raise RemoteError("BadParams", "text is a string")
        await anyio.to_thread.run_sync(desktop.type_text, text)
        return {}


async def main(instance: Instance) -> None:
    # As the user, "the user's session" is this process's own.
    user = run_here if instance is Instance.USER else windows.user_launcher
    agent = Agent(user=user, instance=instance)
    if instance is Instance.USER:
        agent.methods.update(Desktop().methods())
        await serve_port(Port.USER, agent)
        return
    metrics = Agent(instance=instance)
    metrics.methods["gpu"] = Gpu().sample
    async with anyio.create_task_group() as tg:
        tg.start_soon(serve_port, Port.SYSTEM, agent)
        tg.start_soon(serve_port, Port.METRICS, metrics)


async def serve_port(port: Port, agent: Agent) -> None:
    # Once per streak: a VM started without this port fails every REOPEN.
    failing = False
    while True:
        try:
            stream = windows.Port(port)
        except OSError as e:
            if not failing:
                log.warning("%s: %s", port, e)
            failing = True
            await anyio.sleep(REOPEN)
            continue
        failing = False
        log.info("serving %s", port)
        async with stream:
            # serve's task group wraps the port's errors in a group.
            try:
                await agent.serve(stream)
            except* OSError as group:
                log.warning("%s: %s", port, group.exceptions)
        await anyio.sleep(REOPEN)


def run() -> None:
    p = argparse.ArgumentParser(prog="vmagent-guest")
    p.add_argument(
        "--instance", type=Instance, choices=list(Instance), default=Instance.SYSTEM
    )
    args = p.parse_args()
    path = log_file(args.instance)
    path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=path,
        level=logging.INFO,
        format="%(asctime)s %(name)s: %(message)s",
    )
    # pythonw has no stderr: a crash is in the log, or nowhere.
    try:
        anyio.run(main, args.instance)
    except BaseException:
        log.exception("the agent stopped")
        raise


if __name__ == "__main__":
    run()
