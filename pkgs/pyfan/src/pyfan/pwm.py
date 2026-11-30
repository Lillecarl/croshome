"""Write the PWM chip, and hand it back to the BIOS curves.

The nct6798 keeps the last manual duty when the process dies; nothing else
takes the fans back. So `take` saves each channel's `pwmN_enable` and value
to `saved.json` in the state directory first, and `release` restores them:
on exit, and from systemd's ExecStopPost after a crash. Without a saved
file, release sets SmartFan IV (5), the BIOS curve.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Final

from . import hwmon

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    import anyio

MANUAL: Final = 1
SMARTFAN: Final = 5
SAVED: Final = "saved.json"


class ChipError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Saved:
    channel: int
    enable: int
    value: int


def to_raw(percent: float) -> int:
    return max(0, min(255, round(percent * 255 / 100)))


def to_percent(raw: int) -> float:
    return raw * 100 / 255


async def find_chip(name: str, root: anyio.Path = hwmon.HWMON_ROOT) -> anyio.Path:
    """The hwmon directory of the one chip named `name`. hwmonN numbers
    change between boots, so the name is the address."""
    found = [
        p
        async for p in root.iterdir()
        if (await (p / "name").read_text()).strip() == name
    ]
    if len(found) != 1:
        raise ChipError(f"expected one hwmon chip named {name}, found {len(found)}")
    return found[0]


async def _int(path: anyio.Path) -> int:
    return int((await path.read_text()).strip())


async def snapshot(chip: anyio.Path, channels: Iterable[int]) -> dict[int, Saved]:
    return {
        ch: Saved(
            ch, await _int(chip / f"pwm{ch}_enable"), await _int(chip / f"pwm{ch}")
        )
        for ch in channels
    }


async def take(
    chip: anyio.Path, saved: Mapping[int, Saved], state_dir: anyio.Path
) -> None:
    await state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_dir / f"{SAVED}.tmp"
    await tmp.write_text(json.dumps([asdict(s) for s in saved.values()]))
    await tmp.rename(state_dir / SAVED)
    for ch in saved:
        await (chip / f"pwm{ch}_enable").write_text(f"{MANUAL}\n")


async def write(chip: anyio.Path, channel: int, percent: float) -> int:
    raw = to_raw(percent)
    await (chip / f"pwm{channel}").write_text(f"{raw}\n")
    return raw


async def release(
    chip: anyio.Path, channels: Iterable[int], state_dir: anyio.Path
) -> list[Saved]:
    """Restore the saved state of `channels`; SmartFan for one never saved."""
    path = state_dir / SAVED
    saved: dict[int, Saved] = {}
    if await path.exists():
        saved = {s["channel"]: Saved(**s) for s in json.loads(await path.read_text())}
    out = [saved.get(ch, Saved(ch, SMARTFAN, 255)) for ch in channels]
    for s in out:
        if s.enable == MANUAL:
            await (chip / f"pwm{s.channel}").write_text(f"{s.value}\n")
        await (chip / f"pwm{s.channel}_enable").write_text(f"{s.enable}\n")
    await path.unlink(missing_ok=True)
    return out
