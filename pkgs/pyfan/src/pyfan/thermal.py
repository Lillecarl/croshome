"""One-node heatsink model: `T(t) = Tss + (T0 - Tss)·e^(-t/τ)`.

`Tss = inlet + R·P` and `τ = R·C`, with R the die-to-air resistance at the
current fan duty and C the heatsink's heat capacity. The NH-U9S holds about
350 J/K (pkgs/pyfan/README.md), so τ is 1 to 2 minutes: a fan change reaches
the temperature over minutes, and a short burst of power barely moves it.
"""

from __future__ import annotations

import itertools
import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Curve, Predict


def interp(curve: Curve, x: float) -> float:
    if x <= curve[0][0]:
        return curve[0][1]
    for (x0, y0), (x1, y1) in itertools.pairwise(curve):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return curve[-1][1]


def steady_state(p: Predict, duty: float, watts: float, inlet: float) -> float:
    return inlet + interp(p.r_total, duty) * watts


def time_constant(p: Predict, duty: float) -> float:
    return interp(p.r_total, duty) * p.capacity


def time_to(limit: float, now: float, tss: float, tau: float) -> float:
    """Seconds until the temperature, now `now` and heading for `tss`,
    reaches `limit`. Infinite if it never does."""
    if now >= limit:
        return 0.0
    if tss <= limit:
        return math.inf
    return -tau * math.log((tss - limit) / (tss - now))


def lowest_duty(p: Predict, watts: float, inlet: float, target: float) -> float:
    """The lowest whole-percent duty whose steady state is at or below
    `target`; 100 if none is."""
    for duty in range(101):
        if steady_state(p, duty, watts, inlet) <= target:
            return float(duty)
    return 100.0
