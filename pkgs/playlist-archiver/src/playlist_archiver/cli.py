"""`playlist-archiver run` and `playlist-archiver status`; results as JSON on stdout."""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
from pathlib import Path

from . import config as config_mod
from .archive import archive_all
from .state import State


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="playlist-archiver", description=__doc__)
    parser.add_argument("-v", "--verbose", action="count", default=0, help="-v progress, -vv yt-dlp's own output")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="archive every playlist once, one after another")
    run.add_argument("--config", type=Path, required=True)
    run.add_argument("--state", type=Path, required=True, help="SQLite file")

    status = commands.add_parser("status", help="entries per state, per playlist")
    status.add_argument("--state", type=Path, required=True)
    status.add_argument("--failures", action="store_true", help="list failed entries with their errors")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    level = {0: logging.WARNING, 1: logging.INFO}.get(args.verbose, logging.DEBUG)
    logging.basicConfig(level=level, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    if args.verbose < 2:
        logging.getLogger("yt_dlp").setLevel(max(level, logging.INFO))

    state = State(args.state)
    try:
        if args.command == "run":
            results = archive_all(config_mod.load(args.config), state)
            output: object = {name: dataclasses.asdict(counts) for name, counts in results.items()}
            failed = any(counts.failed for counts in results.values())
        else:
            output = state.failures() if args.failures else state.summary()
            failed = False
    finally:
        state.close()
    json.dump(output, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
