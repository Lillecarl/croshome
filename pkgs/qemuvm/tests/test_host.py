from __future__ import annotations

import os
from typing import TYPE_CHECKING

import anyio
import pytest
from qemuvm import host
from qemuvm.config import Seed

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.anyio

ADDR = "0000:09:00.0"


def fake_pci(root: Path, driver: str | None) -> anyio.Path:
    """A sysfs PCI tree whose writes are kept as files; the kernel's side effects are not."""
    device = root / "devices" / ADDR
    device.mkdir(parents=True)
    (device / "driver_override").write_text("")
    (root / "drivers_probe").write_text("")
    if driver is not None:
        drv = root / "drivers" / driver
        drv.mkdir(parents=True)
        (drv / "unbind").write_text("")
        (device / "driver").symlink_to(drv)
    return anyio.Path(root)


async def test_bind_unbinds_the_old_driver_and_probes(tmp_path: Path) -> None:
    pci = fake_pci(tmp_path, "nvidia")
    await host.bind(ADDR, "vfio-pci", pci)
    assert (tmp_path / "devices" / ADDR / "driver_override").read_text() == "vfio-pci\n"
    assert (tmp_path / "drivers" / "nvidia" / "unbind").read_text() == ADDR
    assert (tmp_path / "drivers_probe").read_text() == ADDR


async def test_bind_to_the_current_driver_only_sets_the_override(
    tmp_path: Path,
) -> None:
    pci = fake_pci(tmp_path, "vfio-pci")
    await host.bind(ADDR, "vfio-pci", pci)
    assert (tmp_path / "drivers" / "vfio-pci" / "unbind").read_text() == ""
    assert (tmp_path / "drivers_probe").read_text() == ""


async def test_bind_none_clears_the_override(tmp_path: Path) -> None:
    pci = fake_pci(tmp_path, None)
    await host.bind(ADDR, None, pci)
    assert (tmp_path / "devices" / ADDR / "driver_override").read_text() == "\n"
    assert (tmp_path / "drivers_probe").read_text() == ADDR
    assert await host.driver_of(ADDR, pci) is None


async def test_holders(tmp_path: Path) -> None:
    for pid, target in ((10, "/dev/nvidia0"), (11, "/dev/null")):
        fd = tmp_path / str(pid) / "fd"
        fd.mkdir(parents=True)
        (fd / "3").symlink_to(target)
    (tmp_path / "self").mkdir()
    assert await host.holders(["/dev/nvidia"], anyio.Path(tmp_path)) == {
        10: ["/dev/nvidia0"]
    }
    assert await host.holders([], anyio.Path(tmp_path)) == {}


async def test_lasting_holders_ignores_a_holder_that_closes(tmp_path: Path) -> None:
    fd = tmp_path / "10" / "fd"
    fd.mkdir(parents=True)
    (fd / "3").symlink_to("/dev/nvidia0")
    proc = anyio.Path(tmp_path)

    async def close_soon() -> None:
        await anyio.sleep(0.05)
        (fd / "3").unlink()

    async with anyio.create_task_group() as tg:
        tg.start_soon(close_soon)
        assert await host.lasting_holders(["/dev/nvidia"], proc, interval=0.1) == {}
    (fd / "4").symlink_to("/dev/nvidia0")
    held = await host.lasting_holders(["/dev/nvidia"], proc, tries=2, interval=0.01)
    assert held == {10: ["/dev/nvidia0"]}


async def test_set_proactiveness(tmp_path: Path) -> None:
    knob = tmp_path / "compaction_proactiveness"
    knob.write_text("20\n")
    await host.set_proactiveness(0, anyio.Path(tmp_path))
    assert knob.read_text() == "0"


async def test_seed_copies_once(tmp_path: Path) -> None:
    source = tmp_path / "VARS.fd"
    source.write_bytes(b"old")
    state = tmp_path / "state"
    state.mkdir()
    seeds = [
        Seed(path="tpm/tpm2-00.permall", source=str(source)),
        Seed(path="absent", source=str(tmp_path / "nothing")),
    ]
    uid, gid = os.getuid(), os.getgid()
    await host.seed(anyio.Path(state), seeds, uid, gid)
    assert (state / "tpm" / "tpm2-00.permall").read_bytes() == b"old"
    assert not (state / "absent").exists()
    source.write_bytes(b"new")
    await host.seed(anyio.Path(state), seeds, uid, gid)
    assert (state / "tpm" / "tpm2-00.permall").read_bytes() == b"old"
