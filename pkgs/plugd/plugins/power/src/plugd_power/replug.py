"""A software replug for a charger that stays off after the phone restarts.

A PD charger can keep VBUS off after the phone resets in the middle of a
contract, until the cable is pulled. Presenting the port as a source for a
few seconds looks like a pull to the charger: measured on the FP4, it
attached and negotiated at once (2026-12-28).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import anyio

from plugd_power.limit import bracketed

if TYPE_CHECKING:
    from logging import Logger


async def replug(port: anyio.Path, hold: float, log: Logger) -> bool:
    """Replug *port* if it has no partner; return whether it did."""
    partner = port.with_name(f"{port.name}-partner")
    if not await port.is_dir() or await partner.exists():
        return False
    control = port / "port_type"
    before = bracketed(await control.read_text()) or "dual"
    log.info("no partner on %s: replugging as a source for %s s", port.name, hold)
    await control.write_text("source")
    try:
        await anyio.sleep(hold)
    finally:
        # A port left a source never charges again: restore it even on stop.
        with anyio.CancelScope(shield=True):
            await control.write_text(before)
    return True
