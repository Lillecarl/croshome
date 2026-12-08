"""Move files into Stash's library, then start a scan.

    stash-add PATH... [--into SUBDIR]   move PATHs into library/SUBDIR, scan
    stash-add                           scan only, for files put there another way

stdout: JSON of what moved. Exit 1 if a path is missing or its name is taken.
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

LIBRARY = Path("/mnt/stash/library")
SCAN = "stash-scan.service"


def move(src: Path, dst: Path) -> Path:
    """Contents only, then the source goes.

    Not shutil.move: it copies mode and times too, and the rclone mount owns
    every file as stash, so lillecarl's chmod and utime fail with EPERM.
    """
    if src.is_dir():
        dst.mkdir()
        for child in src.iterdir():
            move(child, dst / child.name)
        src.rmdir()
    else:
        shutil.copyfile(src, dst)
        src.unlink()
    return dst


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument(
        "--into", default="", help="subdirectory of the library, made if missing"
    )
    args = parser.parse_args()

    target = (LIBRARY / args.into).resolve()
    if not target.is_relative_to(LIBRARY):
        print(f"stash-add: --into leaves {LIBRARY}", file=sys.stderr)
        return 1
    # Check every path before moving any, so a bad one moves nothing.
    plan = [(p, target / p.name) for p in args.paths]
    bad = [f"{src}: missing" for src, _ in plan if not src.exists()]
    bad += [f"{dst}: exists" for _, dst in plan if dst.exists()]
    if bad:
        print("stash-add: " + "; ".join(bad), file=sys.stderr)
        return 1

    target.mkdir(parents=True, exist_ok=True)
    moved = [str(move(src, dst)) for src, dst in plan]
    # --no-block: a scan of a large library outlasts any caller's patience.
    subprocess.run(["systemctl", "start", "--no-block", SCAN], check=True)
    print(json.dumps({"moved": moved, "scan": SCAN}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
