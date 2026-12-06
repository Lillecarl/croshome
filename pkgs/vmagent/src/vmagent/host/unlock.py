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


async def unlock(agent: Client, vm: Qmp, pin: str, limit: float = 60) -> bool:
    """Whether it was locked. Raises TimeoutError when it stays locked."""
    codes = [qcode(c) for c in pin]
    if not await locked(agent):
        return False
    with anyio.fail_after(limit):
        await key(vm, "esc")
        await anyio.sleep(CURTAIN)
        for code in codes:
            await key(vm, code)
        # A PIN that does not submit itself on its last digit needs Enter.
        sent_enter = False
        waited = 0.0
        while await locked(agent):
            await anyio.sleep(POLL)
            waited += POLL
            if not sent_enter and waited >= CURTAIN * 2:
                log.info("still locked; pressing Enter")
                await key(vm, "ret")
                sent_enter = True
    return True
