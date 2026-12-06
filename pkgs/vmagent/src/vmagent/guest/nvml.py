"""The GPU's live state through NVML, the library nvidia-smi reads."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable

# Windows ships nvml.dll in System32 with the driver.
LIBRARY: Final = "nvml.dll" if sys.platform == "win32" else "libnvidia-ml.so.1"
TEMPERATURE_GPU: Final = 0
CLOCK_GRAPHICS: Final = 0


class NvmlError(Exception):
    pass


class _Utilization(ctypes.Structure):
    _fields_ = (("gpu", ctypes.c_uint), ("memory", ctypes.c_uint))


class _Memory(ctypes.Structure):
    _fields_ = (
        ("total", ctypes.c_ulonglong),
        ("free", ctypes.c_ulonglong),
        ("used", ctypes.c_ulonglong),
    )


@dataclass(frozen=True, slots=True)
class GpuSample:
    name: str
    temperature_c: int
    power_mw: int
    clock_mhz: int
    busy_percent: int
    vram_used: int
    vram_total: int


class Nvml:
    """The first GPU. Calls block for about a millisecond each."""

    def __init__(self) -> None:
        self.lib = ctypes.CDLL(LIBRARY)
        self.lib.nvmlErrorString.restype = ctypes.c_char_p
        self._check(self.lib.nvmlInit_v2(), "nvmlInit_v2")
        self.device = ctypes.c_void_p()
        self._check(
            self.lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self.device)),
            "nvmlDeviceGetHandleByIndex_v2",
        )

    def _check(self, code: int, call: str) -> None:
        if code != 0:
            msg = f"{call}: {self.lib.nvmlErrorString(code).decode()}"
            raise NvmlError(msg)

    def _uint(self, call: Callable[..., int], *args: int) -> int:
        out = ctypes.c_uint()
        self._check(call(self.device, *args, ctypes.byref(out)), str(call))
        return out.value

    def sample(self) -> GpuSample:
        name = ctypes.create_string_buffer(96)
        self._check(
            self.lib.nvmlDeviceGetName(self.device, name, len(name)),
            "nvmlDeviceGetName",
        )
        util = _Utilization()
        self._check(
            self.lib.nvmlDeviceGetUtilizationRates(self.device, ctypes.byref(util)),
            "nvmlDeviceGetUtilizationRates",
        )
        memory = _Memory()
        self._check(
            self.lib.nvmlDeviceGetMemoryInfo(self.device, ctypes.byref(memory)),
            "nvmlDeviceGetMemoryInfo",
        )
        return GpuSample(
            name=name.value.decode(),
            temperature_c=self._uint(
                self.lib.nvmlDeviceGetTemperature, TEMPERATURE_GPU
            ),
            power_mw=self._uint(self.lib.nvmlDeviceGetPowerUsage),
            clock_mhz=self._uint(self.lib.nvmlDeviceGetClockInfo, CLOCK_GRAPHICS),
            busy_percent=util.gpu,
            vram_used=memory.used,
            vram_total=memory.total,
        )
