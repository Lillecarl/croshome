"""RPM against duty for one fan: where it stalls, and where it starts again.

Down from 100 % in `step` steps, each held `settle` seconds, then up from
0 % in finer steps until the fan spins. Below the stall duty a lower duty
buys no quiet, only a stopped fan; the start duty is what a fan needs to
come back from a stop. Every point is a JSON line on stdout.
"""

from __future__ import annotations

import json
import logging
import statistics
import sys
import time
from typing import TYPE_CHECKING

import anyio

from . import gpu, hwmon, pwm

if TYPE_CHECKING:
    from collections.abc import Sequence

log = logging.getLogger(__name__)


class GuardTripped(RuntimeError):
    pass


async def _temp(address: str) -> float | None:
    chip, _, label = address.removeprefix("hwmon:").partition("/")
    for c in await hwmon.read_all():
        if c.name == chip:
            for t in c.temps:
                if t.label == label:
                    return t.celsius
    return None


async def _rpm(chip: anyio.Path, tach: Sequence[int]) -> dict[int, int]:
    """Median of three reads a second apart, per tach: one read can catch
    the chip mid-update."""
    reads: dict[int, list[int]] = {ch: [] for ch in tach}
    for i in range(3):
        if i:
            await anyio.sleep(1)
        for ch in tach:
            reads[ch].append(int((await (chip / f"fan{ch}_input").read_text()).strip()))
    return {ch: int(statistics.median(v)) for ch, v in reads.items()}


async def _point(
    chip: anyio.Path,
    pwms: Sequence[int],
    tach: Sequence[int],
    duty: float,
    settle: float,
    guard: tuple[str, float],
    phase: str,
) -> dict[int, int]:
    for ch in pwms:
        await pwm.write(chip, ch, duty)
    await anyio.sleep(settle)
    rpm = await _rpm(chip, tach)
    t = await _temp(guard[0])
    print(
        json.dumps(
            {"time": time.time(), "phase": phase, "duty": duty, "rpm": rpm, "guard": t}
        ),
        flush=True,
    )
    if t is None or t >= guard[1]:
        for ch in pwms:
            await pwm.write(chip, ch, 100)
        raise GuardTripped(f"{guard[0]} at {t}, limit {guard[1]}")
    return rpm


async def run(
    chip_name: str,
    pwms: Sequence[int],
    tach: Sequence[int],
    guard: tuple[str, float],
    settle: float,
    step: float,
    state_dir: anyio.Path,
) -> int:
    if await (state_dir / pwm.SAVED).exists():
        print(
            f"{state_dir / pwm.SAVED} exists: the service holds the fans; stop it first",
            file=sys.stderr,
        )
        return 2
    chip = await pwm.find_chip(chip_name)
    saved = await pwm.snapshot(chip, pwms)
    await pwm.take(chip, saved, state_dir)
    try:
        duty = 100.0
        stall: float | None = None
        while duty >= 0:
            rpm = await _point(chip, pwms, tach, duty, settle, guard, "down")
            if stall is None and any(r == 0 for r in rpm.values()):
                stall = duty
            duty = round(duty - step, 6)
        top = 100.0 if stall is None else min(100.0, stall + 4 * step)
        duty = 0.0
        while duty <= top:
            rpm = await _point(chip, pwms, tach, duty, settle, guard, "up")
            if all(r > 0 for r in rpm.values()):
                break
            duty = round(duty + step / 2, 6)
    except GuardTripped as e:
        log.error("%s; fans at 100 %%", e)  # noqa: TRY400 -- an expected stop, not a bug: no traceback
        return 1
    finally:
        with anyio.CancelScope(shield=True):
            restored = await pwm.release(chip, pwms, state_dir)
            log.info("released: %s", restored)
    return 0


async def _guard(
    chip: anyio.Path, pwms: Sequence[int], guard: tuple[str, float], t: float | None
) -> None:
    """At the limit, or unreadable: every held channel to 100 %, and stop."""
    if t is None or t >= guard[1]:
        for ch in pwms:
            await pwm.write(chip, ch, 100)
        raise GuardTripped(f"{guard[0]} at {t}, limit {guard[1]}")


async def hold(
    chip_name: str,
    pwms: Sequence[int],
    duty: float,
    seconds: float,
    interval: float,
    guard: tuple[str, float],
    gpus: Sequence[str],
    state_dir: anyio.Path,
) -> int:
    """Hold `pwms` at `duty` for `seconds`, printing every temperature and
    tach each `interval`: what a floor does to the machine. Another pyfan
    may drive other channels meanwhile, with its own state directory."""
    if await (state_dir / pwm.SAVED).exists():
        print(
            f"{state_dir / pwm.SAVED} exists: something holds these fans",
            file=sys.stderr,
        )
        return 2
    chip = await pwm.find_chip(chip_name)
    saved = await pwm.snapshot(chip, pwms)
    await pwm.take(chip, saved, state_dir)
    start = time.monotonic()
    try:
        while time.monotonic() - start < seconds:
            for ch in pwms:
                await pwm.write(chip, ch, duty)
            chips = await hwmon.read_all()
            temps: dict[str, float | None] = {
                f"hwmon:{c.name}/{t.label}": t.celsius for c in chips for t in c.temps
            }
            for pci in gpus:
                g = await gpu.read(pci)
                temps[f"gpu:{pci}"] = g.celsius if g else None
            rpm = {
                f.channel: f.rpm for c in chips if c.name == chip_name for f in c.fans
            }
            row = {"time": time.time(), "duty": duty, "temps": temps, "rpm": rpm}
            print(json.dumps(row), flush=True)
            await _guard(chip, pwms, guard, temps.get(guard[0]))
            await anyio.sleep(interval)
    except GuardTripped as e:
        log.error("%s; fans at 100 %%", e)  # noqa: TRY400 -- an expected stop, not a bug: no traceback
        return 1
    finally:
        with anyio.CancelScope(shield=True):
            restored = await pwm.release(chip, pwms, state_dir)
            log.info("released: %s", restored)
    return 0
