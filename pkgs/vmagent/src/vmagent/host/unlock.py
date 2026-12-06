"""Get past Windows' lock screen by typing the PIN on the VM's keyboard.

A PIN cannot drive autologon, which needs the account password; typing it
at the lock screen works for any account. The system agent says whether the
lock screen is up: LogonUI.exe runs only while it is.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final

import anyio

if TYPE_CHECKING:
    from qemuvm.qmp import Qmp

    from .client import Client

log = logging.getLogger(__name__)

QMP: Final = "/run/qemuvm-win11/vmagent.qmp"
# The lock screen's curtain takes this long to lift after a key.
CURTAIN: Final = 2.0
KEY_GAP: Final = 0.15
# Windows announces nothing when it unlocks; LogonUI going away is the sign.
POLL: Final = 0.5
# After Enter, before typing again.
ATTEMPT_WAIT: Final = 15.0


def qcode(char: str) -> str:
    if not char.isdigit():
        msg = f"a PIN is digits; {char!r} is not"
        raise ValueError(msg)
    return char


async def locked(agent: Client) -> bool:
    answer = await agent.call(
        "exec", {"argv": ["tasklist.exe", "/FI", "IMAGENAME eq LogonUI.exe", "/NH"]}
    )
    if not isinstance(answer, dict):
        msg = f"exec answered {answer!r}"
        raise TypeError(msg)
    return "LogonUI.exe" in str(answer.get("stdout", ""))


async def key(vm: Qmp, code: str) -> None:
    await vm.execute("send-key", {"keys": [{"type": "qcode", "data": code}]})
    await anyio.sleep(KEY_GAP)


async def until_unlocked(agent: Client, wait: float) -> bool:
    """Whether it unlocked within `wait` seconds."""
    with anyio.move_on_after(wait):
        while await locked(agent):  # noqa: ASYNC110 — nothing announces an unlock; see POLL
            await anyio.sleep(POLL)
        return True
    return False


async def unlock(
    agent: Client, vm: Qmp, pin: str, limit: float = 150, attempts: int = 4
) -> bool:
    """Whether it was locked. Raises TimeoutError when it stays locked.

    The first keys can go nowhere: on 2 of ~8 boots (2026-12-06) LogonUI ran
    but a single typing left it locked. Each attempt types again, so keep
    `attempts` well under Windows' PIN lockout.
    """
    codes = [qcode(c) for c in pin]
    if not await locked(agent):
        return False
    with anyio.fail_after(limit):
        for attempt in range(1, attempts + 1):
            log.info("typing the PIN, attempt %d", attempt)
            await key(vm, "esc")
            await anyio.sleep(CURTAIN)
            for code in codes:
                await key(vm, code)
            if await until_unlocked(agent, CURTAIN * 2):
                return True
            # A PIN that does not submit itself on its last digit needs Enter.
            log.info("still locked; pressing Enter")
            await key(vm, "ret")
            if await until_unlocked(agent, ATTEMPT_WAIT):
                return True
        msg = f"still locked after {attempts} attempts"
        raise TimeoutError(msg)
    return True
