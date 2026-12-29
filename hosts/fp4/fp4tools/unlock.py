"""Unlock the FP4: log in at the greeter, or unlock the desk's lock screen.

Typing is refused on both, so the digits go in as real touches. Each screen
has its own PIN pad, in CSS px on the 432x936 desk:

- lock screen: Lock.svelte's PIN pad, columns 132/216/300, rows 424..676.
- greeter: the same PIN pad, lower down: columns 132/216/300, rows 464..716.
  Measured from a screenshot of the Svelte greeter, 2026-12-17.

Both submit on the fourth digit (pinLength 4).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import anyio

from .desk import Desk, status, wake
from .touch import presses

if TYPE_CHECKING:
    from .link import Phone

COLUMNS: Final = (132, 216, 300)
LOCK_ROWS: Final = (424, 508, 592, 676)
GREETER_ROWS: Final = (464, 548, 632, 716)
PAD: Final = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "erase", "0", "enter")
#: The session comes up a few seconds after the greeter takes the PIN.
SESSION_SECONDS: Final = 20.0
#: How often the session's start is looked for: su and domicile give no event for it.
LOOK_SECONDS: Final = 1.0
DEFAULT_PIN: Final = "1234"


def pad_position(key: str, rows: tuple[int, ...]) -> tuple[float, float]:
    index = PAD.index(key)
    return COLUMNS[index % 3], rows[index // 3]


async def session_up(
    phone: Phone, seconds: float = SESSION_SECONDS
) -> dict[str, bool] | None:
    """The user's desk status once it answers, or ``None`` after ``seconds``."""
    with anyio.move_on_after(seconds):
        while (user := await status(phone, Desk.USER)) is None:  # noqa: ASYNC110 - no event for a new session
            await anyio.sleep(LOOK_SECONDS)
        return user
    return None


async def unlock(phone: Phone, pin: str = DEFAULT_PIN) -> dict[str, str | bool | None]:
    """Unlock whichever screen shows; ``locked`` is False on success."""
    user = await status(phone, Desk.USER)
    if user is None:
        if await status(phone, Desk.GREETER) is None:
            return {"screen": "none", "locked": None}
        await wake(phone, Desk.GREETER)
        await anyio.sleep(0.8)
        await presses(phone, [pad_position(digit, GREETER_ROWS) for digit in pin])
        return {"screen": "greeter", **(await session_up(phone) or {"locked": None})}
    if not user["locked"]:
        return {"screen": "desk", **user}
    await wake(phone)
    await anyio.sleep(0.8)
    await presses(phone, [pad_position(digit, LOCK_ROWS) for digit in pin])
    await anyio.sleep(2)
    return {"screen": "lock", **(await status(phone, Desk.USER) or {"locked": True})}
