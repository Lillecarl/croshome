"""One round of readings, keyed by the source addresses in config.py."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import anyio

from . import gpu, hwmon

if TYPE_CHECKING:
    from .config import Settings

POWERCAP_ROOT: Final = anyio.Path("/sys/class/powercap")


@dataclass(frozen=True, slots=True)
class Reading:
    temps: dict[str, float | None]
    """Every hwmon temperature, plus every address the config names; None
    for one that could not be read this round."""
    power: dict[str, float]
    rpm: dict[int, int | None]
    """The PWM chip's tachometers, by channel."""


def energy_watts(
    prev: tuple[float, float] | None, joules: float, now: float, wrap: float
) -> float | None:
    """Watts between two energy counter readings; None for the first. The
    counter wraps at `wrap` joules."""
    if prev is None or now <= prev[1]:
        return None
    delta = joules - prev[0]
    if delta < 0:
        delta += wrap
    return delta / (now - prev[1])


def wanted(settings: Settings) -> set[str]:
    out: set[str] = set()
    for f in settings.fans:
        for s in f.sensors:
            out.add(s.source)
            if s.predict:
                out.add(s.predict.inlet)
                out.update(s.predict.power)
    return out


async def _rapl(root: anyio.Path, zone: str) -> tuple[float, float] | None:
    """(joules, wrap in joules) of the powercap zone named `zone`."""
    async for d in root.iterdir():
        try:
            if (await (d / "name").read_text()).strip() != zone:
                continue
            uj = int((await (d / "energy_uj").read_text()).strip())
            wrap = int((await (d / "max_energy_range_uj").read_text()).strip())
        except OSError, ValueError:
            continue
        return uj / 1e6, wrap / 1e6
    return None


class Reader:
    """Stateful only for the energy counters, which give power as a rate."""

    def __init__(
        self,
        settings: Settings,
        hwmon_root: anyio.Path = hwmon.HWMON_ROOT,
        powercap_root: anyio.Path = POWERCAP_ROOT,
        sysfs_pci: anyio.Path = gpu.SYSFS_PCI,
    ) -> None:
        self._settings = settings
        self._wanted = wanted(settings)
        self._hwmon = hwmon_root
        self._powercap = powercap_root
        self._pci = sysfs_pci
        self._energy: dict[str, tuple[float, float]] = {}

    def _rate(
        self, address: str, joules: float, now: float, wrap: float
    ) -> float | None:
        w = energy_watts(self._energy.get(address), joules, now, wrap)
        self._energy[address] = (joules, now)
        return w

    async def read(self) -> Reading:
        now = time.monotonic()
        chips = await hwmon.read_all(self._hwmon)
        temps: dict[str, float | None] = dict.fromkeys(
            (
                a
                for a in self._wanted
                if not a.startswith(("rapl:", "hwmon-energy:", "gpu-power:"))
            ),
            None,
        )
        for c in chips:
            for t in c.temps:
                key = f"hwmon:{c.name}/{t.label}"
                temps[key] = max(t.celsius, temps.get(key) or -273.0)
        rpm: dict[int, int | None] = {}
        for c in chips:
            if c.name == self._settings.chip:
                rpm = {f.channel: f.rpm for f in c.fans}
                break
        power: dict[str, float] = {}
        pcis = {
            a.split(":", 1)[1]
            for a in self._wanted
            if a.startswith(("gpu:", "gpu-power:"))
        }
        for pci in sorted(pcis):
            g = await gpu.read(pci, self._pci)
            temps[f"gpu:{pci}"] = g.celsius if g else None
            if g:
                power[f"gpu-power:{pci}"] = g.power_watts
        for a in sorted(self._wanted):
            kind, _, rest = a.partition(":")
            match kind:
                case "rapl":
                    if (e := await _rapl(self._powercap, rest)) and (
                        w := self._rate(a, e[0], now, e[1])
                    ) is not None:
                        power[a] = w
                case "hwmon-energy":
                    chip, _, n = rest.partition("/")
                    for c in chips:
                        j = c.energy_joules.get(int(n)) if c.name == chip else None
                        if j is not None:
                            if (w := self._rate(a, j, now, float("inf"))) is not None:
                                power[a] = w
                            break
        return Reading(temps=temps, power=power, rpm=rpm)
