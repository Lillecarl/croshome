"""Make the FP4 modem use the eSIM before ModemManager starts.

At boot the modem opens no session on the eSIM (UIM slot 2), so
ModemManager finds "sim-missing". This binds the eSIM's USIM as the primary
GW session and power-cycles the card until the USIM is ready.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from typing import Final

QMICLI: Final = "qmicli"
DEVICE: Final = "qrtr://0"
SLOT: Final = 2
# The modem has no event for "UIM service up" or "application ready" that a
# oneshot can wait on, so this polls, bounded.
WAIT_S: Final = 120.0
STEP_S: Final = 2.0


def qmi(*args: str) -> str | None:
    done = subprocess.run(
        [QMICLI, "-p", "-d", DEVICE, *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        print(f"qmicli {' '.join(args)}: {done.stderr.strip()}", file=sys.stderr)
        return None
    return done.stdout


def slot_block(status: str, slot: int) -> str:
    """The card status lines of one slot."""
    match = re.search(
        rf"^Slot \[{slot}\]:\n(.*?)(?=^Slot \[|\Z)", status, re.MULTILINE | re.DOTALL
    )
    return match.group(1) if match else ""


def usim_aid(block: str) -> str | None:
    match = re.search(
        r"Application type:\s+'usim.*?Application ID:\s*\n\s*([0-9A-F:]+)",
        block,
        re.DOTALL,
    )
    return match.group(1) if match else None


def app_state(block: str) -> str | None:
    match = re.search(r"Application state:\s+'([^']+)'", block)
    return match.group(1) if match else None


def bound_to(status: str) -> str | None:
    match = re.search(r"Primary GW:\s+(.*)", status)
    return match.group(1).strip() if match else None


def card_status(deadline: float) -> str | None:
    while time.monotonic() < deadline:
        status = qmi("--uim-get-card-status")
        if status is not None and "Card state: 'present'" in slot_block(status, SLOT):
            return status
        time.sleep(STEP_S)
    return None


def main() -> int:
    deadline = time.monotonic() + WAIT_S
    status = card_status(deadline)
    if status is None:
        print(f"no card in slot {SLOT}", file=sys.stderr)
        return 1

    if app_state(slot_block(status, SLOT)) is None:
        # The card lists no application until it is powered up afresh.
        qmi(f"--uim-sim-power-off={SLOT}")
        qmi(f"--uim-sim-power-on={SLOT}")
        status = card_status(deadline)
        if status is None:
            return 1

    aid = usim_aid(slot_block(status, SLOT))
    if aid is None:
        print(f"no USIM on slot {SLOT}: is an eSIM profile enabled?", file=sys.stderr)
        return 1

    if bound_to(status) != f"slot '{SLOT}', application '1'":
        qmi(
            "--uim-change-provisioning-session="
            f"slot={SLOT},activate=yes,session-type=primary-gw-provisioning,aid={aid}"
        )

    # A bound USIM can stay "detected"; a power cycle makes it ready.
    cycle_at = time.monotonic() + 10.0
    cycled = False
    while time.monotonic() < deadline:
        status = qmi("--uim-get-card-status") or ""
        state = app_state(slot_block(status, SLOT))
        if state == "ready":
            print(f"eSIM ready on slot {SLOT}")
            return 0
        if not cycled and time.monotonic() > cycle_at:
            cycled = True
            qmi(f"--uim-sim-power-off={SLOT}")
            qmi(f"--uim-sim-power-on={SLOT}")
        time.sleep(STEP_S)
    print(f"the USIM on slot {SLOT} never became ready", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
