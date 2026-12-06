from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import anyio

from . import host
from .config import load
from .run import run


def main() -> None:
    p = argparse.ArgumentParser(prog="qemuvm")
    p.add_argument("-v", "--verbose", action="store_true", help="log each step")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, text in (
        (
            "prepare",
            "as root: free the PCI devices, hugepages, CPUs and state for a start",
        ),
        ("run", "as the VM's user: the helpers and QEMU, until QEMU exits"),
        ("release", "as root: undo prepare"),
    ):
        sub.add_parser(name, help=text).add_argument("config", type=Path)
    args = p.parse_args()
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(name)s: %(message)s",
    )
    config = load(args.config)
    match args.cmd:
        case "prepare":
            try:
                anyio.run(host.prepare, config)
            except host.StartRefused as e:
                logging.getLogger("qemuvm").error("%s", e)  # noqa: TRY400 — the reason, not a bug
                sys.exit(1)
        case "release":
            anyio.run(host.release, config)
        case "run":
            sys.exit(anyio.run(run, config))
