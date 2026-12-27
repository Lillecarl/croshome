from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
from pathlib import Path

import anyio

from plugd.bus import Scope
from plugd.daemon import FLUSH_INTERVAL, Options, serve
from plugd.notify import notify
from plugd.plugin import bus_name
from plugd.supervisor import discover


def _state_dir(scope: Scope) -> Path:
    # systemd's StateDirectory= sets this for both instances.
    if state := os.environ.get("STATE_DIRECTORY"):
        return Path(state.split(":")[0])
    if scope is Scope.SYSTEM:
        return Path("/var/lib/plugd")
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return Path(base) / "plugd"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="plugd", description=main.__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--system", dest="scope", action="store_const", const=Scope.SYSTEM)
    scope.add_argument("--session", dest="scope", action="store_const", const=Scope.SESSION)
    parser.add_argument(
        "--config", type=Path, help="JSON: {settings: {plugin: {...}}, disabled: [plugin], flush_interval: seconds}"
    )
    parser.add_argument("--bus-address", help="connect here instead of the scope's bus")
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--list", action="store_true", help="print the installed plugins as JSON and exit")
    parser.add_argument("-v", "--verbose", action="count", default=0)
    return parser


async def _run(options: Options) -> None:
    async with anyio.create_task_group() as tg:
        tg.start_soon(serve, options)
        with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
            async for _ in signals:
                notify("STOPPING=1")
                tg.cancel_scope.cancel()
                return


def main() -> None:
    """plugd: one async daemon that hosts Python plugins and exports them on D-Bus."""
    args = _parser().parse_args()
    logging.basicConfig(
        level=[logging.WARNING, logging.INFO, logging.DEBUG][min(args.verbose, 2)],
        format="%(name)s: %(message)s",
        stream=sys.stderr,
    )
    config = json.loads(args.config.read_text()) if args.config else {}
    specs = discover(config.get("settings", {}), frozenset(config.get("disabled", [])))
    if args.list:
        json.dump(
            [
                {"name": s.name, "class": f"{s.cls.__module__}.{s.cls.__qualname__}", "bus_name": bus_name(s.name)}
                for s in specs
            ],
            sys.stdout,
        )
        sys.stdout.write("\n")
        return
    options = Options(
        scope=args.scope,
        state_dir=args.state_dir or _state_dir(args.scope),
        bus_address=args.bus_address,
        flush_interval=float(config.get("flush_interval", FLUSH_INTERVAL)),
        specs=specs,
    )
    anyio.run(_run, options, backend="asyncio")
