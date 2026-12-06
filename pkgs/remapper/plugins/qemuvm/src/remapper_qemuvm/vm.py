"""QMP arguments and events. No IO."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from qemuvm.qmp import Json
    from remapper.config import UsbDevice

INPUT_ID: Final = "remapper-input"
# QEMU toggles its grab on this chord; ctrl-ctrl, the default, is easy to hit in a game.
GRAB_TOGGLE: Final = "ctrl-scrolllock"


def usb_id(device: UsbDevice) -> str:
    return f"usb-{device.vendor}-{device.product}"


def usb_host(device: UsbDevice) -> Json:
    return {
        "driver": "usb-host",
        "id": usb_id(device),
        "vendorid": int(device.vendor, 16),
        "productid": int(device.product, 16),
    }


def input_linux(path: str) -> Json:
    """The guest device as an evdev input. QEMU grabs it on open, and passes key repeats on.

    QEMU hands its events to the keyboard activated last; the VM's usb-kbd
    is its only one.
    """
    return {
        "qom-type": "input-linux",
        "id": INPUT_ID,
        "evdev": path,
        "repeat": True,
        "grab-toggle": GRAB_TOGGLE,
    }


def stopped(event: Json) -> bool:
    """Whether a QMP event means the guest is gone. A reset keeps the input."""
    return event.get("event") == "SHUTDOWN"
