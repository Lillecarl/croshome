"""The fan decision: pure functions from readings and state to duties.

Up is gradual and down is slower. A fan climbs at its `up_rate` toward
what its sensors ask, and jumps only when a sensor is past its curve or the
thermal model says the target is close. It falls only after every sensor
has asked for less for `down_delay` seconds, then at `down_rate`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from . import thermal

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .config import Fan, Predict, Settings


def ema(prev: float | None, value: float, dt: float, tau: float) -> float:
    if prev is None or tau <= 0:
        return value
    return prev + (1 - math.exp(-dt / tau)) * (value - prev)


def smooth(
    prev: Mapping[str, float], raw: Mapping[str, float | None], dt: float, tau: float
) -> dict[str, float]:
    """Smoothed readings; a source that failed this round drops out."""
    return {k: ema(prev.get(k), v, dt, tau) for k, v in raw.items() if v is not None}


Window = tuple[tuple[float, dict[str, float]], ...]


def sustained(
    window: Window, now: float, raw: Mapping[str, float], span: float
) -> tuple[Window, dict[str, float]]:
    """The window with this round added and older rounds dropped, and each
    key's lowest value in it: the level held for `span` seconds. Not a
    moving average, which would climb through every level in between and
    move the fans in steps (sg1-fan measured that)."""
    kept = (*((t, v) for t, v in window if now - t < span), (now, dict(raw)))
    keys = set().union(*(v for _, v in kept))
    return kept, {k: min(v[k] for _, v in kept if k in v) for k in keys}


def total_power(p: Predict, power: Mapping[str, float]) -> float | None:
    """The sum of the readable sources; None when none is readable."""
    readable = [power[k] for k in p.power if k in power]
    return sum(readable) if readable else None


@dataclass(frozen=True, slots=True)
class FanState:
    duty: float
    low_since: float | None = None
    floor_since: float | None = None
    """Since when an idle_stop fan has had nothing to do at its floor."""
    running_since: float | None = None
    """When a stopped fan was last kicked; None for one that never stopped."""


SPINUP: Final = 10.0
"""Seconds a kicked fan gets to show RPM before its tach can raise the alarm."""


@dataclass(frozen=True, slots=True)
class Targets:
    up: float
    down: float
    urgent: bool
    why: str


def fan_targets(
    fan: Fan,
    temps: Mapping[str, float],
    power: Mapping[str, float],
    duty: float,
    fail_duty: float,
) -> Targets:
    """`temps` and `power` are keyed by source address; `duty` is the fan's
    present duty, which the thermal model needs for its τ."""
    up = down = fan.floor
    urgent = False
    why = "floor"
    for s in fan.sensors:
        t = temps.get(s.key)
        if t is None:
            if s.required:
                return Targets(fail_duty, fail_duty, True, f"{s.name} unreadable")
            if s.missing > up:
                up, why = s.missing, f"{s.name} unreadable"
            down = max(down, s.missing)
            continue
        u = thermal.interp(s.curve, t)
        if u > up:
            up, why = u, f"{s.name} {t:.1f}°C"
        down = max(down, thermal.interp(s.curve, t + fan.down_margin))
        if t >= s.curve[-1][0]:
            urgent = True
        p = s.predict
        if p is None or (watts := total_power(p, power)) is None:
            continue
        inlet = temps.get(p.inlet, p.inlet_default)
        u = thermal.lowest_duty(p, watts, inlet, p.target)
        if u > up:
            up, why = u, f"{s.name}: {watts:.0f} W at inlet {inlet:.1f}°C"
        down = max(
            down, thermal.lowest_duty(p, watts, inlet, p.target - fan.down_margin)
        )
        tss = thermal.steady_state(p, duty, watts, inlet)
        if (
            thermal.time_to(p.target, t, tss, thermal.time_constant(p, duty))
            < fan.horizon
        ):
            urgent = True
    return Targets(min(up, 100.0), min(max(down, fan.floor), 100.0), urgent, why)


def step_fan(
    state: FanState, targets: Targets, now: float, dt: float, fan: Fan
) -> FanState:
    if fan.idle_stop and state.duty == 0:
        if targets.up > fan.floor:
            return FanState(
                duty=min(100.0, max(targets.up, fan.start)), running_since=now
            )
        return state
    if targets.up > state.duty:
        duty = (
            targets.up
            if targets.urgent
            else min(targets.up, state.duty + fan.up_rate * dt)
        )
        return replace(state, duty=duty, low_since=None, floor_since=None)
    if (
        fan.idle_stop
        and targets.down <= fan.floor
        and state.duty <= fan.floor + fan.deadband
    ):
        if state.floor_since is None:
            return replace(state, low_since=None, floor_since=now)
        if now - state.floor_since >= fan.down_delay:
            return FanState(duty=0.0)
        return state
    if targets.down >= state.duty - fan.deadband:
        return replace(state, low_since=None, floor_since=None)
    if state.low_since is None:
        return replace(state, low_since=now, floor_since=None)
    if now - state.low_since < fan.down_delay:
        return state
    return replace(
        state, duty=max(targets.down, state.duty - fan.down_rate * dt), floor_since=None
    )


def alarm(
    settings: Settings,
    raw: Mapping[str, float | None],
    rpm: Mapping[int, int | None],
    states: Mapping[str, FanState],
    now: float,
) -> str | None:
    """A reason to run every fan at `fail_duty` now, whatever the fans ask.
    A fan's tach counts only while it runs at its floor or above, and not in
    the first `SPINUP` seconds after a kick from a stop."""
    for f in settings.fans:
        for s in f.sensors:
            t = raw.get(s.source)
            if s.crit is not None and t is not None and t >= s.crit:
                return f"{s.name} at {t:.1f}°C, crit {s.crit}"
        st = states[f.name]
        if st.duty < f.floor or (
            st.running_since is not None and now - st.running_since < SPINUP
        ):
            continue
        for ch, low in f.tach.items():
            r = rpm.get(ch)
            if r is None or r < low:
                return f"fan on pwm{ch} reads {r} RPM, under {low:.0f}"
    return None


def duties(
    settings: Settings, states: Mapping[str, FanState], alarm: str | None
) -> dict[int, float]:
    if alarm:
        return {p: settings.fail_duty for f in settings.fans for p in f.pwms}
    return {p: states[f.name].duty for f in settings.fans for p in f.pwms}
