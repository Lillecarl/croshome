"""A charge limit through the charger's ``charge_behaviour``: the battery rests, the phone runs from the charger."""

from __future__ import annotations

from enum import StrEnum


class Behaviour(StrEnum):
    AUTO = "auto"
    INHIBIT_CHARGE = "inhibit-charge"
    FORCE_DISCHARGE = "force-discharge"


def bracketed(text: str) -> str | None:
    """The selected entry of a sysfs choice list: ``auto`` from ``[auto] inhibit-charge``."""
    for word in text.split():
        if word.startswith("[") and word.endswith("]"):
            return word[1:-1]
    return None


def active(text: str) -> Behaviour | None:
    """The selected ``charge_behaviour``, or ``None`` when none is or it is unknown."""
    word = bracketed(text)
    try:
        return Behaviour(word) if word is not None else None
    except ValueError:
        return None


def decide(percentage: float | None, limit: float, resume: float, current: Behaviour | None) -> Behaviour | None:
    """The behaviour to set, or ``None`` to leave it.

    Inhibit at *limit*, charge again at *resume* or below; in between the
    current behaviour stays, so the charger does not toggle at the edge.
    *limit* 0 turns the limit off and leaves the setting to others.
    """
    if limit <= 0 or percentage is None:
        return None
    if percentage >= limit:
        wanted = Behaviour.INHIBIT_CHARGE
    elif percentage <= resume:
        wanted = Behaviour.AUTO
    else:
        return None
    return wanted if wanted != current else None
