#!/usr/bin/env python3
"""Build Waydroid's minigbm gralloc for arm64 inside a LineageOS 20 tree.

Runs in the Containerfile's image with the tree mounted at /src. Each step
is skipped once done, so a rerun resumes. Usage: build.py [--minigbm URL REF]

Output: /src/collect/ holds the vendor files, laid out as under /vendor.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path("/src")
LINEAGE = "https://github.com/LineageOS/android.git"
BRANCH = "lineage-20.0"
MANIFEST_SCRIPT = (
    "https://raw.githubusercontent.com/waydroid/android_vendor_waydroid/"
    "lineage-20/manifest_scripts/generate-manifest.sh"
)
TARGET = "lineage_waydroid_arm64-userdebug"
PRODUCT = "waydroid_arm64"
MODULES = (
    "libminigbm_gralloc_gbm_mesa",
    "android.hardware.graphics.allocator@4.0-service.minigbm_gbm_mesa",
    "android.hardware.graphics.mapper@4.0-impl.minigbm_gbm_mesa",
    "gralloc.minigbm_gbm_mesa",
    "libgbm_mesa_wrapper",
)
# What the modules install, relative to the product's vendor directory.
WANTED = ("minigbm", "gbm_mesa")


def run(command: str, cwd: Path = SRC) -> None:
    print(f"+ {command}", file=sys.stderr, flush=True)
    subprocess.run(["bash", "-c", command], cwd=cwd, check=True)


def sync(jobs: int) -> None:
    if not (SRC / ".repo").exists():
        run(f"repo init -u {LINEAGE} -b {BRANCH} --git-lfs --depth=1 --no-clone-bundle")
        run("repo sync -c --no-tags build/make")
        run(f"curl -fsSL {MANIFEST_SCRIPT} | bash")
    run(
        f"repo sync -c -j{jobs} --no-tags --no-clone-bundle --optimized-fetch --force-sync"
    )


def use_minigbm(url: str, ref: str) -> None:
    tree = SRC / "external/minigbm"
    run(
        f"git fetch --depth=50 {url} {ref} && git checkout --detach FETCH_HEAD",
        cwd=tree,
    )
    run("git log --oneline -n 8", cwd=tree)


def build(jobs: int) -> None:
    run(
        ". build/envsetup.sh && apply-waydroid-patches && lunch "
        f"{TARGET} && m -j{jobs} {' '.join(MODULES)}"
    )


def collect() -> None:
    vendor = SRC / f"out/target/product/{PRODUCT}/vendor"
    out = SRC / "collect"
    shutil.rmtree(out, ignore_errors=True)
    for path in sorted(vendor.rglob("*")):
        if path.is_file() and any(word in path.name for word in WANTED):
            target = out / path.relative_to(vendor)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            print(target.relative_to(out))


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--minigbm", nargs=2, metavar=("URL", "REF"))
    parser.add_argument("--jobs", type=int, default=16)
    parser.add_argument("--skip-sync", action="store_true")
    args = parser.parse_args()
    if not args.skip_sync:
        sync(args.jobs)
    if args.minigbm:
        use_minigbm(*args.minigbm)
    build(args.jobs)
    collect()
    return 0


if __name__ == "__main__":
    sys.exit(main())
