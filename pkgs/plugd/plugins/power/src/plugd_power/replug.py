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


async def replug(port: anyio.Path, role: str, hold: float, log: Logger) -> bool:
    """Replug *port* if it has no partner or is not in *role*; return whether it did.

    The port ends in *role*, not the role it had: a replug cut short by a
    kill leaves the port a source, which next to a dual-role power bank
    has a partner and charges the bank from the phone.
    """
    partner = port.with_name(f"{port.name}-partner")
    if not await port.is_dir():
        return False
    control = port / "port_type"
    current = bracketed(await control.read_text())
    if current == role and await partner.exists():
        return False
    log.info("%s is %s, partner %s: replugging for %s s", port.name, current, await partner.exists(), hold)
    await control.write_text("source")
    try:
        await anyio.sleep(hold)
    finally:
        await leave_source(control, role, hold)
    log.info("%s back to %s", port.name, role)
    return True


async def leave_source(control: anyio.Path, role: str, hold: float) -> None:
    """End a port's source role through the sink role, in *role*.

    Source straight to dual resets the port, and a dual-role power bank can
    win the source role: the phone then charges the bank. tcpm keeps an
    attached sink when the type widens to dual. A port left a source never
    charges again, so this runs even when the caller is cancelled.

    Source to sink can leave the phone the source all the same (fp4
    2026-12-28 13:44, power_role ``[source]`` under port_type ``[sink]``),
    and tcpm ignores a write of the type the port has. Dual then sink
    attaches it as the sink.
    """
    power_role = control.with_name("power_role")
    with anyio.CancelScope(shield=True):
        await control.write_text("sink")
        await anyio.sleep(hold)
        if await power_role.exists() and bracketed(await power_role.read_text()) == "source":
            await control.write_text("dual")
            await anyio.sleep(hold)
            await control.write_text("sink")
            await anyio.sleep(hold)
        await control.write_text(role)


async def reclaim_sink(port: anyio.Path, role: str, hold: float, log: Logger) -> bool:
    """Attach *port* again as the sink when a PD partner made it the source; return whether it did.

    A dual-role power bank that resets, as when its own charger is plugged
    in, can win the source role: fp4 2026-12-28 13:15 fed the bank 1.6 A
    from 25 %, and the bank refused a power role swap. An unpowered USB
    device has no PD, so a phone that powers a stick or a keyboard keeps
    the source role.
    """
    partner = port.with_name(f"{port.name}-partner")
    try:
        if bracketed(await (port / "power_role").read_text()) != "source":
            return False
        if (await (partner / "supports_usb_power_delivery").read_text()).strip() != "yes":
            return False
    except OSError:
        return False
    log.info("%s is the source to a PD partner: attaching as the sink", port.name)
    await leave_source(port / "port_type", role, hold)
    return True
