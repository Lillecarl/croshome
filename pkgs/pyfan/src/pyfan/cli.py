from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

import anyio

from . import hwmon


async def _read(root: anyio.Path) -> None:
    chips = await hwmon.read_all(root)
    json.dump([asdict(c) for c in chips], sys.stdout, indent=1)
    sys.stdout.write("\n")


def main() -> None:
    p = argparse.ArgumentParser(prog="pyfan")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser(
        "read", help="print every hwmon temperature, fan and PWM as JSON"
    )
    r.add_argument(
        "--root", default=str(hwmon.HWMON_ROOT), help="hwmon class directory"
    )
    args = p.parse_args()
    match args.cmd:
        case "read":
            anyio.run(_read, anyio.Path(args.root))
