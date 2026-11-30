from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path

import anyio

from . import config, gpu, hwmon, pwm, service, sweep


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
    sw = sub.add_parser(
        "sweep", help="RPM against duty for one fan, down to 0 and back up (root)"
    )
    sw.add_argument("--chip", default="nct6798")
    sw.add_argument(
        "--pwm",
        type=int,
        action="append",
        required=True,
        help="a channel to drive; repeat for a fan group",
    )
    sw.add_argument(
        "--tach",
        type=int,
        action="append",
        required=True,
        help="a tachometer to read; repeat",
    )
    sw.add_argument(
        "--guard",
        default="hwmon:k10temp/Tctl=80",
        metavar="SOURCE=LIMIT",
        help="a raw temperature that sets 100 %% and stops the sweep at the limit",
    )
    sw.add_argument("--settle", type=float, default=10.0, help="seconds per point")
    sw.add_argument(
        "--step", type=float, default=5.0, help="duty step %% going down; half going up"
    )
    sw.add_argument("--state-dir", default="/run/pyfan")
    hd = sub.add_parser(
        "hold", help="hold channels at one duty and log every sensor (root)"
    )
    hd.add_argument("--chip", default="nct6798")
    hd.add_argument("--pwm", type=int, action="append", required=True)
    hd.add_argument("--duty", type=float, required=True)
    hd.add_argument("--seconds", type=float, default=600.0)
    hd.add_argument("--interval", type=float, default=10.0)
    hd.add_argument("--guard", default="hwmon:k10temp/Tctl=80", metavar="SOURCE=LIMIT")
    hd.add_argument("--gpu", action="append", default=[], metavar="PCI")
    hd.add_argument(
        "--state-dir",
        default="/run/pyfan-hold",
        help="its own, so a pyfan run can drive the other channels",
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
        case "hold":
            source, _, limit = args.guard.rpartition("=")
            sys.exit(
                anyio.run(
                    sweep.hold,
                    args.chip,
                    args.pwm,
                    args.duty,
                    args.seconds,
                    args.interval,
                    (source, float(limit)),
                    args.gpu,
                    anyio.Path(args.state_dir),
                )
            )
        case "sweep":
            source, _, limit = args.guard.rpartition("=")
            sys.exit(
                anyio.run(
                    sweep.run,
                    args.chip,
                    args.pwm,
                    args.tach,
                    (source, float(limit)),
                    args.settle,
                    args.step,
                    anyio.Path(args.state_dir),
                )
            )
