"""The host side of a start and a stop, as root: PCI drivers, hugepages, CPUs, state."""

from __future__ import annotations

import logging
import os
import pwd
import subprocess
from functools import partial
from typing import TYPE_CHECKING, Final

import anyio

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from .config import PciDevice, Seed, VmConfig

log = logging.getLogger(__name__)

VFIO: Final = "vfio-pci"
SYSFS_PCI: Final = anyio.Path("/sys/bus/pci")
PROC: Final = anyio.Path("/proc")
PROC_VM: Final = anyio.Path("/proc/sys/vm")
HUGEPAGES: Final = anyio.Path("/sys/kernel/mm/hugepages/hugepages-2048kB/nr_hugepages")
DEV_VFIO: Final = anyio.Path("/dev/vfio")
HOLDER_TRIES: Final = 10
HOLDER_INTERVAL: Final = 0.1


class StartRefused(Exception):
    """The VM cannot start; the message says why."""


async def driver_of(address: str, pci: anyio.Path = SYSFS_PCI) -> str | None:
    link = pci / "devices" / address / "driver"
    if not await link.is_symlink():
        return None
    return (await link.readlink()).name


async def bind(address: str, driver: str | None, pci: anyio.Path = SYSFS_PCI) -> None:
    """Move `address` to `driver`; None lets the kernel pick, as at boot.

    The unbind blocks while a process holds the device open.
    """
    device = pci / "devices" / address
    await (device / "driver_override").write_text(f"{driver or ''}\n")
    current = await driver_of(address, pci)
    if current is not None:
        if current == driver:
            return
        await (device / "driver" / "unbind").write_text(address)
    await (pci / "drivers_probe").write_text(address)


async def iommu_group(address: str, pci: anyio.Path = SYSFS_PCI) -> str:
    return (await (pci / "devices" / address / "iommu_group").readlink()).name


async def holders(
    prefixes: Sequence[str], proc: anyio.Path = PROC
) -> dict[int, list[str]]:
    """Each process with a file open under one of `prefixes`, and those files."""
    found: dict[int, list[str]] = {}
    if not prefixes:
        return found
    async for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            async for fd in (entry / "fd").iterdir():
                with_target = str(await fd.readlink())
                if with_target.startswith(tuple(prefixes)):
                    found.setdefault(int(entry.name), []).append(with_target)
        # The process exited, or is a kernel thread with no fd table to read.
        except FileNotFoundError, ProcessLookupError, PermissionError:
            continue
    return found


async def systemctl(*args: str) -> None:
    await anyio.run_process(["systemctl", *args], stdout=None, stderr=None)


async def pin_slices(slices: Sequence[str], cpus: str) -> None:
    for name in slices:
        await systemctl("set-property", "--runtime", "--", name, f"AllowedCPUs={cpus}")


async def allocate_hugepages(count: int, proc_vm: anyio.Path = PROC_VM) -> None:
    await (proc_vm / "drop_caches").write_text("3")
    await (proc_vm / "compact_memory").write_text("1")
    await HUGEPAGES.write_text(str(count))
    got = int(await HUGEPAGES.read_text())
    if got < count:
        await HUGEPAGES.write_text("0")
        msg = f"got {got} of {count} 2 MiB hugepages; memory is too fragmented"
        raise StartRefused(msg)


async def seed(
    state_dir: anyio.Path, seeds: Sequence[Seed], uid: int, gid: int
) -> None:
    for item in seeds:
        dest = state_dir / item.path
        if await dest.exists():
            continue
        source = anyio.Path(item.source)
        if not await source.exists():
            log.warning("seed %s: %s is missing; starting empty", item.path, source)
            continue
        await dest.parent.mkdir(parents=True, exist_ok=True)
        await dest.write_bytes(await source.read_bytes())
        await dest.chmod(0o600)
        log.info("seeded %s from %s", dest, source)
    # Directories the seeds made are root's until handed over.
    async for path in state_dir.rglob("*"):
        os.chown(path, uid, gid)


async def lasting_holders(
    prefixes: Sequence[str],
    proc: anyio.Path = PROC,
    *,
    tries: int = HOLDER_TRIES,
    interval: float = HOLDER_INTERVAL,
) -> dict[int, list[str]]:
    """Holders still there after `tries` looks.

    pyfan opens NVML for about 18 ms per read; one look can catch that.
    Nothing announces a close, so this looks again.
    """
    held = await holders(prefixes, proc)
    for _ in range(tries - 1):
        if not held:
            break
        await anyio.sleep(interval)
        held = await holders(prefixes, proc)
    return held


async def prepare(config: VmConfig) -> None:
    user = pwd.getpwnam(config.user)
    for unit in config.stop_units:
        await systemctl("stop", unit)
    held = await lasting_holders(config.holders)
    if held:
        lines = "\n".join(
            f"  pid {pid}: {', '.join(paths)}" for pid, paths in held.items()
        )
        msg = f"still in use after stopping {', '.join(config.stop_units)}:\n{lines}"
        raise StartRefused(msg)

    for device in config.pci:
        await bind(device.address, VFIO)
        if await driver_of(device.address) != VFIO:
            msg = f"{device.address} did not bind to {VFIO}"
            raise StartRefused(msg)
    for group in {await iommu_group(d.address) for d in config.pci}:
        os.chown(DEV_VFIO / group, user.pw_uid, user.pw_gid)
    for path in config.devices:
        os.chown(path, user.pw_uid, user.pw_gid)

    await seed(anyio.Path(config.state_dir), config.seeds, user.pw_uid, user.pw_gid)

    if config.hugepages:
        await allocate_hugepages(config.hugepages)
    await set_proactiveness(0)
    if config.host_cpus:
        await pin_slices(config.slices, config.host_cpus)


async def set_proactiveness(value: int, proc_vm: anyio.Path = PROC_VM) -> None:
    """0 while the VM runs. VFIO pins all guest RAM, so proactive compaction
    fails nearly every time and retries without end: kcompactd held one of
    the host's two CPUs at 96% (2026-12-06, 2.8M failures, 120k successes)."""
    await (proc_vm / "compaction_proactiveness").write_text(str(value))


async def rebind(device: PciDevice) -> None:
    await bind(device.address, None)
    got = await driver_of(device.address)
    if got != device.host_driver:
        log.warning("%s is on %s, not %s", device.address, got, device.host_driver)


async def release(config: VmConfig) -> None:
    """Undo `prepare`. Every step runs even when one fails, and twice is harmless."""
    failed: list[str] = []

    async def attempt(name: str, step: Callable[[], Awaitable[object]]) -> None:
        try:
            await step()
        except (OSError, subprocess.CalledProcessError) as e:
            log.error("release: %s: %s", name, e)  # noqa: TRY400 — not fatal: the rest must run
            failed.append(name)

    if config.all_cpus:
        await attempt(
            "unpin slices", partial(pin_slices, config.slices, config.all_cpus)
        )
    if config.hugepages:
        await attempt("free hugepages", partial(HUGEPAGES.write_text, "0"))
    await attempt(
        "compaction", partial(set_proactiveness, config.compaction_proactiveness)
    )
    for device in config.pci:
        if device.host_driver:
            await attempt(f"rebind {device.address}", partial(rebind, device))
    for unit in config.stop_units:
        await attempt(f"start {unit}", partial(systemctl, "start", "--no-block", unit))
    if failed:
        msg = f"release did not finish: {', '.join(failed)}"
        raise RuntimeError(msg)
