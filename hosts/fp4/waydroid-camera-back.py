"""Make Waydroid's external camera a back camera, for apps that ask for one.

Android's external camera HAL always reports LENS_FACING_EXTERNAL, and apps
such as BankID's QR scanner open only a back camera. This reads the stock
HAL library out of the vendor image, changes the one instruction that sets
the lens facing (movs r0, #2 -> movs r0, #1: EXTERNAL -> BACK) and installs
the result in Waydroid's overlay. It patches only the library it was written
against; any other refuses, and the stock library stays.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Final

LIBRARY: Final = "/lib/camera.device@3.4-external-impl.so"
# The stock library of the Waydroid MAINLINE arm64 vendor image of 2026-10.
STOCK_SHA256: Final = "9c72c224d1f192466880f7a7c8f3132607e562fe01d38ebc4f3d5ef046ceff0b"
# ExternalCameraDevice::initDefaultCharsKeys, at .text 0x24b98: movs r1, #5;
# movs r0, #2 (the value); ... movt r1, #8 (the tag, ANDROID_LENS_FACING).
OFFSET: Final = 0x23B9A
STOCK: Final = bytes.fromhex("0220")
BACK: Final = bytes.fromhex("0120")


def patched(stock: bytes) -> bytes:
    if hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError("not the library this patch was written for")
    if stock[OFFSET : OFFSET + len(STOCK)] != STOCK:
        raise ValueError(f"no movs r0, #2 at {OFFSET:#x}")
    return stock[:OFFSET] + BACK + stock[OFFSET + len(BACK) :]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--image", type=Path, required=True, help="Waydroid's vendor.img"
    )
    parser.add_argument(
        "--overlay", type=Path, required=True, help="the overlay's vendor directory"
    )
    args = parser.parse_args()

    target = args.overlay / LIBRARY.lstrip("/")
    with tempfile.TemporaryDirectory() as scratch:
        dumped = Path(scratch) / "stock.so"
        subprocess.run(
            ["debugfs", "-R", f"dump {LIBRARY} {dumped}", str(args.image)],
            check=True,
            capture_output=True,
        )
        try:
            library = patched(dumped.read_bytes())
        except ValueError as error:
            # A copy patched for an older image would hide this image's own.
            target.unlink(missing_ok=True)
            sys.stderr.write(
                f"waydroid-camera-back: {LIBRARY}: {error}; the camera stays external\n"
            )
            return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(library)
    target.chmod(0o644)
    return 0


if __name__ == "__main__":
    sys.exit(main())
