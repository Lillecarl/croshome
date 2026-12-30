"""Systems on the FP4: switch to one and start a fresh session, or reboot into one.

A reboot waits until the generation's own kernel runs, after stage-0's kexec.
"""

from __future__ import annotations

import sys
import time
from dataclasses import asdict, dataclass
from typing import Final

import anyio
import asyncssh

from .desk import Desk, status
from .link import Phone, PhoneError
from .unlock import DEFAULT_PIN, unlock

PROFILE: Final = "/nix/var/nix/profiles/system"
PROBE: Final = (
    "echo boot_id=$(cat /proc/sys/kernel/random/boot_id);"
    "echo uptime=$(cut -d' ' -f1 /proc/uptime);"
    "echo system=$(readlink /run/booted-system);"
    "grep -q mobile-nixos.kexec=yes /proc/cmdline && echo kexec=1 || echo kexec=0;"
    "echo state=$(systemctl is-system-running)"
)
#: States after which the boot is done; "degraded" means a unit failed, which the caller reads.
BOOTED: Final = frozenset({"running", "degraded"})
#: How often a rebooting phone is asked: it gives no event while it is down.
LOOK_SECONDS: Final = 5.0
PROBE_SECONDS: Final = 20.0
#: A switch that restarts the modem and the session services takes about a minute.
SWITCH_SECONDS: Final = 600.0
#: The greeter comes up a few seconds after the session ends; logind gives the shell no event for it.
GREETER_SECONDS: Final = 60.0
LOOK_GREETER_SECONDS: Final = 1.0


def say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


@dataclass(frozen=True, slots=True)
class Boot:
    boot_id: str
    uptime: float
    system: str
    kexec: bool
    state: str


def boot_of(text: str) -> Boot | None:
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    try:
        return Boot(
            boot_id=fields["boot_id"],
            uptime=float(fields["uptime"]),
            system=fields["system"],
            kexec=fields["kexec"] == "1",
            state=fields["state"],
        )
    except KeyError, ValueError:
        return None


async def probe() -> Boot | None:
    """The phone's boot, over a connection of its own, or ``None`` while it does not answer."""
    with anyio.move_on_after(PROBE_SECONDS):
        try:
            async with Phone() as phone:
                return boot_of(await phone.text(PROBE, check=False))
        except OSError, PhoneError:
            return None
    return None


async def set_profile(phone: Phone, system: str) -> None:
    await phone.run(f"nix-env -p {PROFILE} --set {system}")
    say(f"system profile set to {system}")


async def seat_session(phone: Phone) -> str | None:
    out = await phone.text("loginctl list-sessions --no-legend", check=False)
    return next(
        (fields[0] for fields in map(str.split, out.splitlines()) if "seat0" in fields),
        None,
    )


@dataclass(frozen=True, slots=True)
class Switch:
    state: str
    result: str
    status: str

    @property
    def running(self) -> bool:
        return self.state in {"activating", "reloading"}

    @property
    def succeeded(self) -> bool:
        # systemctl shows an unknown unit as inactive with Result=success, so only "active" counts.
        return self.state == "active" and self.result == "success"


def switch_of(text: str) -> Switch | None:
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    try:
        return Switch(
            fields["ActiveState"], fields["Result"], fields["ExecMainStatus"]
        )
    except KeyError:
        return None


async def look_switch(unit: str) -> Switch | None:
    """The switch unit's state, over a connection of its own, or ``None`` while the phone does not answer."""
    with anyio.move_on_after(PROBE_SECONDS):
        try:
            async with Phone() as phone:
                return switch_of(
                    await phone.text(
                        f"systemctl show {unit} -p ActiveState,Result,ExecMainStatus",
                        check=False,
                    )
                )
        except OSError, PhoneError, asyncssh.Error:
            return None
    return None


async def switch(phone: Phone, system: str) -> dict[str, object] | None:
    """Run the switch as a unit on the phone, and read its result: ``None`` when it succeeded.

    The switch can restart the modem and so drop the link it was started over (croshome#70).
    The unit runs on regardless, and a new connection reads how it ended.
    """
    unit = f"agent-switch-{int(time.time())}"
    # RemainAfterExit keeps the result readable: an inactive transient unit is unloaded at once.
    try:
        await phone.run(
            f"systemd-run --unit={unit} --service-type=oneshot -p RemainAfterExit=yes"
            f" {system}/bin/switch-to-configuration switch",
            check=False,
        )
    except OSError, asyncssh.Error:
        say("the link dropped during the switch; asking the phone again")
    ended: Switch | None = None
    with anyio.move_on_after(SWITCH_SECONDS):
        while (ended := await look_switch(unit)) is None or ended.running:  # noqa: ASYNC110 - a reconnecting reader has no unit event to wait on
            await anyio.sleep(LOOK_SECONDS)
    if ended is None or ended.running:
        return {"error": f"no switch result after {SWITCH_SECONDS:.0f} s", "unit": unit}
    async with Phone() as fresh:
        if not ended.succeeded:
            log = await fresh.text(f"journalctl -u {unit} -o cat -n 40", check=False)
            await fresh.run(f"systemctl reset-failed {unit}", check=False)
            return {
                "error": "switch-to-configuration failed",
                "status": ended.status,
                "log": log[-2000:],
            }
        await fresh.run(f"systemctl stop {unit}", check=False)
    return None


async def deploy(
    phone: Phone, system: str, pin: str = DEFAULT_PIN
) -> dict[str, object]:
    """Switch to ``system``, end the seat's session so the shell starts anew, and log in again."""
    await set_profile(phone, system)
    if (failed := await switch(phone, system)) is not None:
        return failed
    say("switched")
    async with Phone() as fresh:
        return await restart_session(fresh, system, pin)


async def restart_session(phone: Phone, system: str, pin: str) -> dict[str, object]:
    session = await seat_session(phone)
    if session is not None:
        await phone.run(f"loginctl terminate-session {session}")
        say(f"ended session {session}")
    # Until the greeter answers, the old session may still: an unlock then reaches the session that is ending.
    with anyio.move_on_after(GREETER_SECONDS):
        while await status(phone, Desk.GREETER) is None:  # noqa: ASYNC110 - logind gives no event for the greeter
            await anyio.sleep(LOOK_GREETER_SECONDS)
    result = await unlock(phone, pin)
    # The greeter logs in to a desk that may still show its lock screen.
    if result["locked"] is not False:
        result = await unlock(phone, pin)
    return {"system": system, **result}


async def reboot(system: str | None, within: float) -> tuple[int, dict[str, object]]:
    """Reboot, into ``system`` when given, and wait until it has booted."""
    before = await probe()
    if before is None:
        return 1, {"error": "the phone does not answer: nothing rebooted"}
    async with Phone() as phone:
        if system is not None:
            await set_profile(phone, system)
        await phone.run(
            f"systemd-run --unit=agent-reboot-{int(time.time())} --collect systemctl reboot"
        )
    say(f"rebooting (boot {before.boot_id})")
    started = time.monotonic()
    last = ""
    with anyio.move_on_after(within):
        while True:
            await anyio.sleep(LOOK_SECONDS)
            boot = await probe()
            elapsed = time.monotonic() - started
            if boot is None:
                now = "down"
            elif boot.boot_id == before.boot_id:
                now = "still the old boot"
            elif not boot.kexec:
                now = "up without kexec: stage-0 or the boot.img kernel"
            elif boot.state not in BOOTED:
                now = f"kexec'd, systemd {boot.state}"
            else:
                say(f"booted in {elapsed:.0f} s, systemd {boot.state}")
                return 0, {**asdict(boot), "seconds": round(elapsed)}
            if now != last:
                say(f"{elapsed:4.0f} s: {now}")
                last = now
    return 1, {"error": f"no finished boot after {within:.0f} s", "last": last}
