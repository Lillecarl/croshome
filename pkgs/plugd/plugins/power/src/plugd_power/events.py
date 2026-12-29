"""Events the power plugin publishes to other plugins."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from plugd import Event

if TYPE_CHECKING:
    from plugd import Stamp


@dataclass(frozen=True, slots=True)
class Sampled(Event):
    """The power plugin took a sample: others sample on the same timer, so
    the CPU wakes once for all of them. Less often with the screen off.
    """

    when: Stamp
    screen_on: bool
