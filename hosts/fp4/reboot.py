#!/usr/bin/env agent-python
"""Reboot the FP4 and wait until the generation's own kernel runs, after stage-0's kexec.

stdout: one JSON object with the new boot's id, booted system, seconds
taken and systemd state. stderr: progress. Exit 1 when the phone cannot be
reached first, or does not finish booting before the timeout.

Usage: reboot.py [--host HOST] [--timeout SECONDS] [--set SYSTEM]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from typing import Final

SSH_OPTIONS: Final = (
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=5",
    "-o", "ServerAliveInterval=5",
    "-o", "ServerAliveCountMax=1",
)  # fmt: skip
PROBE: Final = (
    "echo boot_id=$(cat /proc/sys/kernel/random/boot_id);"
    "echo uptime=$(cut -d' ' -f1 /proc/uptime);"
    "echo system=$(readlink /run/booted-system);"
    "grep -q mobile-nixos.kexec=yes /proc/cmdline && echo kexec=1 || echo kexec=0;"
    "echo state=$(systemctl is-system-running)"
)
#: States after which the boot is done; "degraded" means a unit failed, which the caller reads.
BOOTED: Final = frozenset({"running", "degraded"})
POLL_SECONDS: Final = 5.0


@dataclass(frozen=True, slots=True)
class Boot:
    boot_id: str
    uptime: float
    system: str
    kexec: bool
    state: str


def ssh(
    host: str, command: str, timeout: float
) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["ssh", *SSH_OPTIONS, host, command],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None


def probe(host: str) -> Boot | None:
    """The phone's boot, or ``None`` while it does not answer."""
    result = ssh(host, PROBE, timeout=20)
    if result is None or "boot_id=" not in result.stdout:
        return None
    fields = dict(
        line.split("=", 1) for line in result.stdout.splitlines() if "=" in line
    )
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


def say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="fp4.bb.internal")
    parser.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="seconds until the boot counts as failed",
    )
    parser.add_argument(
        "--set",
        metavar="SYSTEM",
        help="a system store path to make the boot default first",
    )
    args = parser.parse_args()

    before = probe(args.host)
    if before is None:
        say(f"{args.host} does not answer: nothing rebooted")
        return 1
    if args.set:
        result = ssh(
            args.host,
            f"sudo nix-env -p /nix/var/nix/profiles/system --set {args.set}",
            timeout=60,
        )
        if result is None or result.returncode != 0:
            say(
                f"setting the system profile failed: {result.stderr.strip() if result else 'timeout'}"
            )
            return 1
        say(f"system profile set to {args.set}")

    started = time.monotonic()
    unit = f"agent-reboot-{int(time.time())}"
    result = ssh(
        args.host,
        f"sudo systemd-run --unit={unit} --collect systemctl reboot",
        timeout=30,
    )
    if result is None or result.returncode != 0:
        say(
            f"the reboot did not start: {result.stderr.strip() if result else 'timeout'}"
        )
        return 1
    say(f"rebooting {args.host} (boot {before.boot_id})")

    last = ""
    while time.monotonic() - started < args.timeout:
        time.sleep(POLL_SECONDS)
        boot = probe(args.host)
        elapsed = time.monotonic() - started
        if boot is None:
            status = "down"
        elif boot.boot_id == before.boot_id:
            status = "still the old boot"
        elif not boot.kexec:
            status = "up without kexec: stage-0 or the boot.img kernel"
        elif boot.state not in BOOTED:
            status = f"kexec'd, systemd {boot.state}"
        else:
            say(f"booted in {elapsed:.0f} s, systemd {boot.state}")
            print(json.dumps({**asdict(boot), "seconds": round(elapsed)}))
            return 0
        if status != last:
            say(f"{elapsed:4.0f} s: {status}")
            last = status
    say(f"no finished boot after {args.timeout:.0f} s (last: {last})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
