"""Make Waydroid's external camera a back camera, for apps that ask for one.

Android's external camera HAL always reports LENS_FACING_EXTERNAL, and apps
such as BankID's QR scanner open only a back camera. This reads the stock
HAL library out of the vendor image, changes the one instruction that sets
the lens facing (movs r0, #2 -> movs r0, #1: EXTERNAL -> BACK) and installs
the result in Waydroid's overlay. It patches only the library it was written
against; any other refuses, and the stock library stays.

It also gives the HAL's config a sensor orientation. The HAL's default is 0,
for landscape tablets: on the phone's portrait display apps then draw the
back camera's landscape frames sideways. The FP4's back sensors need a turn
of 90 degrees clockwise to stand upright (libcamera: rotation 270,
counterclockwise).
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Final

LIBRARY: Final = "/lib/camera.device@3.4-external-impl.so"
CONFIG: Final = "/etc/external_camera_config.xml"
ORIENTATION: Final = 90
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


def oriented(stock: bytes) -> bytes:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(stock, parser=parser)
    device = root.find("Device")
    if device is None:
        raise ValueError("no <Device> element")
    for old in device.findall("Orientation"):
        device.remove(old)
    ET.SubElement(device, "Orientation", degree=str(ORIENTATION))
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def dump(image: Path, path: str, scratch: Path) -> bytes:
    out = scratch / Path(path).name
    subprocess.run(
        ["debugfs", "-R", f"dump {path} {out}", str(image)],
        check=True,
        capture_output=True,
    )
    return out.read_bytes()


def install(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    target.chmod(0o644)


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
    config = args.overlay / CONFIG.lstrip("/")
    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        install(config, oriented(dump(args.image, CONFIG, scratch)))
        try:
            library = patched(dump(args.image, LIBRARY, scratch))
        except ValueError as error:
            # A copy patched for an older image would hide this image's own.
            target.unlink(missing_ok=True)
            sys.stderr.write(
                f"waydroid-camera-back: {LIBRARY}: {error}; the camera stays external\n"
            )
            return 1
    install(target, library)
    return 0


if __name__ == "__main__":
    sys.exit(main())
