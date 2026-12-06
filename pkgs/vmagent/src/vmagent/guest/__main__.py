"""The guest agent: serve the virtio-serial port, for as long as Windows runs."""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
from typing import Final

import anyio

from . import windows
from .server import Agent

PORT: Final = "org.lillecarl.agent"
# The port appears when the driver loads, and nothing announces that.
REOPEN: Final = 2
LOG: Final = (
    Path(os.environ.get("PROGRAMDATA", "C:\\ProgramData")) / "vmagent" / "agent.log"
)

log = logging.getLogger("vmagent")


async def main(port: str) -> None:
    agent = Agent(user=windows.user_launcher)
    while True:
        try:
            stream = windows.Port(port)
        except OSError as e:
            log.warning("%s: %s", port, e)
            await anyio.sleep(REOPEN)
            continue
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
    p.add_argument("--port", default=PORT)
    args = p.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG,
        level=logging.INFO,
        format="%(asctime)s %(name)s: %(message)s",
    )
    # pythonw has no stderr: a crash is in the log, or nowhere.
    try:
        anyio.run(main, args.port)
    except BaseException:
        log.exception("the agent stopped")
        raise


if __name__ == "__main__":
    run()
