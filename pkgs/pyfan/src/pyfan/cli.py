from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict

import anyio

from . import gpu, hwmon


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


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="pyfan")
    sub = p.add_subparsers(dest="cmd", required=True)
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
    match args.cmd:
        case "read":
            anyio.run(_read, anyio.Path(args.root), args.gpu)
