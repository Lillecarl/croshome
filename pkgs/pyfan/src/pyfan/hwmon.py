"""Read /sys/class/hwmon into plain records. Read only: nothing here writes a PWM."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

import anyio

HWMON_ROOT: Final = anyio.Path("/sys/class/hwmon")

_CHANNEL = re.compile(r"^(temp|fan|pwm|power|energy)(\d+)(?:_input)?$")


@dataclass(frozen=True, slots=True)
class Temp:
    channel: int
    label: str
    celsius: float


@dataclass(frozen=True, slots=True)
class Fan:
    channel: int
    label: str
    rpm: int


@dataclass(frozen=True, slots=True)
class Pwm:
    channel: int
    value: int
    """Raw 0-255."""
    enable: int | None
    """nct6775: 1 manual, 5 SmartFan IV (the BIOS curve)."""
    mode: int | None
    """nct6775: 0 DC, 1 PWM."""


@dataclass(frozen=True, slots=True)
class Chip:
    name: str
    path: str
    temps: list[Temp] = field(default_factory=list)
    fans: list[Fan] = field(default_factory=list)
    pwms: list[Pwm] = field(default_factory=list)
    power_watts: dict[int, float] = field(default_factory=dict)
    energy_joules: dict[int, float] = field(default_factory=dict)


async def _read(path: anyio.Path) -> str | None:
    """None for a missing or unreadable attribute: drivers expose files that
    fail on read (EIO, ENODATA) when the sensor behind them is absent."""
    try:
        return (await path.read_text()).strip()
    except OSError:
        return None


async def _read_int(path: anyio.Path) -> int | None:
    text = await _read(path)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


async def read_chip(path: anyio.Path) -> Chip:
    name = await _read(path / "name") or path.name
    chip = Chip(name=name, path=str(path))
    channels: set[tuple[str, int]] = set()
    async for entry in path.iterdir():
        if m := _CHANNEL.match(entry.name):
            channels.add((m[1], int(m[2])))
    for kind, n in sorted(channels):
        label = await _read(path / f"{kind}{n}_label") or f"{kind}{n}"
        match kind:
            case "temp":
                if (v := await _read_int(path / f"temp{n}_input")) is not None:
                    chip.temps.append(Temp(n, label, v / 1000))
            case "fan":
                if (v := await _read_int(path / f"fan{n}_input")) is not None:
                    chip.fans.append(Fan(n, label, v))
            case "pwm":
                if (v := await _read_int(path / f"pwm{n}")) is not None:
                    chip.pwms.append(
                        Pwm(
                            n,
                            v,
                            await _read_int(path / f"pwm{n}_enable"),
                            await _read_int(path / f"pwm{n}_mode"),
                        )
                    )
            case "power":
                v = await _read_int(path / f"power{n}_input")
                if v is None:
                    v = await _read_int(path / f"power{n}_average")
                if v is not None:
                    chip.power_watts[n] = v / 1e6
            case "energy":
                if (v := await _read_int(path / f"energy{n}_input")) is not None:
                    chip.energy_joules[n] = v / 1e6
    return chip


async def read_all(root: anyio.Path = HWMON_ROOT) -> list[Chip]:
    chips = [await read_chip(p) async for p in root.iterdir()]
    return sorted(chips, key=lambda c: c.path)
