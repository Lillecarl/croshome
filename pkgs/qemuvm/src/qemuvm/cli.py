from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import anyio

from . import host, variant
from .config import load
from .run import run

log = logging.getLogger("qemuvm")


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
    v = sub.add_parser(
        "variant", help="as root: start a stopped VM from another config in the store"
    )
    vsub = v.add_subparsers(dest="action", required=True)
    vsub.add_parser("set", help="the config's VM starts from it").add_argument(
        "config", type=Path
    )
    vsub.add_parser("clear", help="the VM starts from its own config").add_argument(
        "name"
    )
    args = p.parse_args()
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(name)s: %(message)s",
    )
    match args.cmd:
        case "prepare":
            try:
                anyio.run(host.prepare, load(args.config))
            except host.StartRefused as e:
                log.error("%s", e)  # noqa: TRY400 — the reason, not a bug
                sys.exit(1)
        case "release":
            anyio.run(host.release, load(args.config))
        case "run":
            sys.exit(anyio.run(run, load(args.config)))
        case "variant":
            try:
                if args.action == "set":
                    print(anyio.run(variant.set_variant, args.config))
                else:
                    print(anyio.run(variant.clear_variant, args.name))
            except variant.VariantRefused as e:
                log.error("%s", e)  # noqa: TRY400 — the reason, not a bug
                sys.exit(1)
