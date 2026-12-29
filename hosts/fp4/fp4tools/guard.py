"""Step aside while a person uses the FP4 (croshome#56).

A finger or a button raises hardware interrupts; the agents' input, written
into the device nodes, raises none (measured 2026-12-28: about 30
``hxcommon`` per real tap, 0 for two ``phone.py`` taps). So a rise in these
counts over a short window means a person is at the phone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import anyio

if TYPE_CHECKING:
    from .link import Phone

#: IRQ name in /proc/interrupts -> what a person pressed. Volume up is
#: ``gpio-keys`` in evdev but ``volume_up`` here.
PHYSICAL: Final = {
    "hxcommon": "touchscreen",
    "pm8941_pwrkey": "power key",
    "pm8941_resin": "volume down",
    "volume_up": "volume up",
}
WINDOW_SECONDS: Final = 2.0
#: What the Himax driver logs when a read of the touch chip fails and it resets
#: the chip. The failing chip raises ``hxcommon`` too, with no finger on the
#: screen (measured 2026-12-29 10:32:39: a reset inside the window tripped the
#: guard while nobody held the phone; croshome#19).
CHIP_RESET: Final = "himax_ts_work: Now reset the Touch chip"
#: The exit code when the tool steps aside, so a caller waits instead of retrying.
IN_USE_EXIT: Final = 3


class InUse(RuntimeError):
    pass


def counts(text: str) -> dict[str, int]:
    """Each named IRQ's count, summed over every CPU, from /proc/interrupts."""
    lines = text.splitlines()
    # The header names one column per CPU; after them come the chip, its own IRQ number and the name.
    cpus = sum(field.startswith("CPU") for field in lines[0].split()) if lines else 0
    found: dict[str, int] = {}
    for line in lines[1:]:
        fields = line.split()
        if len(fields) < cpus + 2 or not fields[0].removesuffix(":").isdigit():
            continue
        found[fields[-1]] = found.get(fields[-1], 0) + sum(
            int(field) for field in fields[1 : 1 + cpus]
        )
    return found


def touched(before: dict[str, int], after: dict[str, int]) -> list[str]:
    """What a person used between two readings, in :data:`PHYSICAL`'s order."""
    return [
        what
        for name, what in PHYSICAL.items()
        if after.get(name, 0) > before.get(name, 0)
    ]


def by_person(used: list[str], chip_reset: bool) -> list[str]:
    """*used* without the touchscreen when the touch chip reset in the window.

    A finger and a reset in the same two seconds read as no touch; the guard
    then acts on a phone a person holds, which is rarer than a reset.
    """
    return [what for what in used if not (chip_reset and what == "touchscreen")]


async def step_aside(phone: Phone, window: float = WINDOW_SECONDS) -> None:
    """Raise :exc:`InUse` when a person touched the phone during *window* seconds."""
    since = (await phone.text("date +%s")).strip()
    before = counts(await phone.text("cat /proc/interrupts"))
    await anyio.sleep(window)
    used = touched(before, counts(await phone.text("cat /proc/interrupts")))
    if "touchscreen" in used:
        resets = await phone.text(
            f"journalctl -k -q -o cat --since @{since} --grep '{CHIP_RESET}'",
            check=False,
        )
        used = by_person(used, CHIP_RESET in resets)
    if used:
        raise InUse(
            f"fp4 in use: {', '.join(used)} in the last {window:g} s; --force to act anyway"
        )
