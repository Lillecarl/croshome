from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
from remapper.config import UsbDevice
from remapper.testing import Recorder
from remapper_qemuvm import Qemuvm
from remapper_qemuvm.config import QemuvmSettings, UsbAttach, UsbDetach, VmStart
from remapper_qemuvm.plugin import plugged
from remapper_qemuvm.vm import usb_host

if TYPE_CHECKING:
    from pathlib import Path

    from qemuvm.qmp import Json

SETTINGS = QemuvmSettings.model_validate(
    {
        "unit": "qemuvm-win.service",
        "qmp": "/run/qemuvm-win/remapper.qmp",
        "vmUsb": [
            {"vendor": "1c4f", "product": "0083"},
            {"vendor": "2dc8", "product": "301c"},
        ],
    }
)


class FakeVm:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Json | None]] = []

    async def execute(self, command: str, arguments: Json | None = None) -> object:
        self.calls.append((command, arguments))
        return {}


def fake_usb(root: Path, *ids: tuple[str, str]) -> Path:
    for n, (vendor, product) in enumerate(ids):
        dev = root / f"1-{n}"
        dev.mkdir()
        (dev / "idVendor").write_text(f"{vendor}\n")
        (dev / "idProduct").write_text(f"{product}\n")
    (root / "usb1").mkdir()  # a root hub entry with no ids of its own is skipped
    return root


def test_usb_host() -> None:
    assert usb_host(UsbDevice(vendor="1c4f", product="0083")) == {
        "driver": "usb-host",
        "id": "usb-1c4f-0083",
        "vendorid": 0x1C4F,
        "productid": 0x0083,
    }


def test_plugged(tmp_path: Path) -> None:
    assert plugged(fake_usb(tmp_path, ("1c4f", "0083"))) == {("1c4f", "0083")}


def test_attach_skips_absent_devices_and_detach_takes_what_it_added(
    tmp_path: Path,
) -> None:
    vm = FakeVm()
    plugin = Qemuvm(SETTINGS, usb_root=fake_usb(tmp_path, ("1c4f", "0083")))
    plugin.vm = vm
    anyio.run(plugin, UsbAttach())
    anyio.run(plugin, UsbAttach())
    assert [c for c, _ in vm.calls] == ["device_add"]
    vm.calls.clear()
    anyio.run(plugin, UsbDetach())
    anyio.run(plugin, UsbDetach())
    assert vm.calls == [("device_del", {"id": "usb-1c4f-0083"})]


def test_vm_start_runs_systemctl() -> None:
    runner = Recorder()
    anyio.run(Qemuvm(SETTINGS, runner), VmStart())
    assert runner.calls == [["systemctl", "start", "--no-block", "qemuvm-win.service"]]
