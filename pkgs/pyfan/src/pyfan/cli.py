from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path

import anyio

from . import config, gpu, hwmon, pwm, service


async def _read(root: anyio.Path, gpus: list[str]) -> None:
    chips = await hwmon.read_all(root)
    readings = [await gpu.read(pci) for pci in gpus]
    json.dump(
        {
            "hwmon": [asdict(c) for c in chips],
            "gpus": {
                pci: asdict(g) if g else None
                for pci, g in zip(gpus, readings, strict=True)
            },
        },
        sys.stdout,
        indent=1,
    )
    sys.stdout.write("\n")


async def _release(settings: config.Settings) -> None:
    chip = await pwm.find_chip(settings.chip)
    restored = await pwm.release(
        chip, service.channels(settings), anyio.Path(settings.state_dir)
    )
    json.dump([asdict(s) for s in restored], sys.stdout)
    sys.stdout.write("\n")


def main() -> None:
    p = argparse.ArgumentParser(prog="pyfan")
    p.add_argument("-v", "--verbose", action="store_true", help="log every duty change")
    sub = p.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="control the fans")
    run.add_argument("config", type=Path)
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="write no PWM; print each round's duties as a JSON line instead",
    )
    rel = sub.add_parser(
        "release", help="hand the configured channels back to the BIOS"
    )
    rel.add_argument("config", type=Path)
    r = sub.add_parser(
        "read", help="print every hwmon sensor, and the named NVIDIA GPUs, as JSON"
    )
    r.add_argument(
        "--root", default=str(hwmon.HWMON_ROOT), help="hwmon class directory"
    )
    r.add_argument(
        "--gpu",
        action="append",
        default=[],
        metavar="PCI",
        help="an NVIDIA GPU to read over NVML, as 0000:09:00.0; null while another driver owns it",
    )
    args = p.parse_args()
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    match args.cmd:
        case "read":
            anyio.run(_read, anyio.Path(args.root), args.gpu)
        case "run":
            sys.exit(anyio.run(service.run, config.load(args.config), args.dry_run))
        case "release":
            anyio.run(_release, config.load(args.config))
