"""NVIDIA GPUs over NVML. Read only.

NVML stays open for one read and no longer: an open session holds
/dev/nvidia*, and that blocks the unbind a VM start needs
(docs/shitbox-gaming-vm.md). One init, read and shutdown costs about 18 ms
with persistence mode on (RTX 3060, driver 595.112.07, measured 2026-11-30).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final

import anyio
import anyio.to_thread
import pynvml

log = logging.getLogger(__name__)

SYSFS_PCI: Final = anyio.Path("/sys/bus/pci/devices")
DRIVER: Final = "nvidia"


@dataclass(frozen=True, slots=True)
class Gpu:
    pci: str
    name: str
    celsius: float
    fan_percent: list[int]
    """Per fan, as the driver commands it. 0 in the card's zero-RPM mode."""
    power_watts: float
    pstate: int


async def bound_to_nvidia(pci: str, sysfs: anyio.Path = SYSFS_PCI) -> bool:
    try:
        driver = await (sysfs / pci / "driver").readlink()
    except OSError:
        return False
    return driver.name == DRIVER


def _read_nvml(pci: str) -> Gpu:
    pynvml.nvmlInit()
    try:
        h = pynvml.nvmlDeviceGetHandleByPciBusId(pci)
        fans = [
            pynvml.nvmlDeviceGetFanSpeed_v2(h, i)
            for i in range(pynvml.nvmlDeviceGetNumFans(h))
        ]
        return Gpu(
            pci=pci,
            name=pynvml.nvmlDeviceGetName(h),
            celsius=float(
                pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU)
            ),
            fan_percent=fans,
            power_watts=pynvml.nvmlDeviceGetPowerUsage(h) / 1000,
            pstate=pynvml.nvmlDeviceGetPerformanceState(h),
        )
    finally:
        pynvml.nvmlShutdown()


async def read(pci: str, sysfs: anyio.Path = SYSFS_PCI) -> Gpu | None:
    """None while another driver (vfio-pci for the VM) owns the card, or
    when NVML fails."""
    if not await bound_to_nvidia(pci, sysfs):
        return None
    try:
        return await anyio.to_thread.run_sync(_read_nvml, pci)
    except pynvml.NVMLError as e:
        log.warning("NVML read of %s failed: %s", pci, e)
        return None
