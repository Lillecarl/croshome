"""Domicile as greetd's login screen: refuse, then let alice in.

The screen is read by OCR. The greeter fills the user field first, so
"alice\\n" moves the focus to the passphrase. A wrong passphrase must show
the refusal and start nothing; the right one must start alice's session as a
logind user session, and greetd must then end the greeter's session.
Before the right one, the test ticks Debug mode; the session must then
carry the config's debugEnv.

The greeter ends its own session once greetd has the one to start. Left to
greetd, it would wait 5 s and then send SIGTERM; a session that starts within
LOGIN_WITHIN of Enter shows the greeter left by itself.

The greeter user's systemd manager and its D-Bus outlive that session: logind
keeps them (class `manager-early`), so only the desktop's processes count.
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vivarium_runner import Machine, Machines

# A cold Chromium on a 2D card, its store over hostfs.
GREETER_UP = 300
# Measured: systemd --user, (sd-pam), dbus-broker-launch, dbus-broker.
USER_MANAGER = {"systemd", "(sd-pam)", "dbus-broker-lau", "dbus-broker"}
# Below greetd's own 5 s wait, with room for PAM and Chromium's exit.
LOGIN_WITHIN = 4.0


async def sessions(vm: Machine) -> list[tuple[str, str]]:
    """Each logind session's user and class."""
    listed = json.loads(
        (await vm.succeed("loginctl list-sessions --json=short")).stdout
    )
    return [(each["user"], each["class"]) for each in listed]


async def test(vms: Machines) -> None:
    desk = vms.desk
    await desk.wait_for_unit("greetd.service")
    # The clock: OCR misses the fields' dim placeholders.
    await desk.wait_for_text(r"^\d{2}:\d{2}$", timeout=GREETER_UP)
    await desk.screenshot("greeter")
    print("[test] the greeter is on the screen")

    await desk.send_chars("alice\n")
    await desk.send_chars("wrong\n")
    await desk.wait_for_text(r"Wrong user", timeout=60)
    await desk.screenshot("refused")
    if (await desk.execute("test -e /tmp/session-started")).returncode == 0:
        raise AssertionError("a wrong passphrase started the session")
    print("[test] a wrong passphrase is refused on screen, and nothing starts")

    # By keyboard: in this guest a pointer click never reaches the page.
    # The checkbox is the passphrase's only neighbour in tab order.
    await desk.send_key("tab", "spc")
    await desk.wait_for_text(r"Not secure", timeout=30)
    await desk.screenshot("debug-mode")
    await desk.send_key("shift-tab")
    print("[test] Debug mode is ticked, and the screen warns")

    await desk.send_chars("hunter2\n")
    entered = time.monotonic()
    started = (
        await desk.wait_until_succeeds("cat /tmp/session-started", timeout=60, poll=0.2)
    ).stdout.strip()
    took = time.monotonic() - entered
    if started != "alice":
        raise AssertionError(f"the session runs as {started!r}, not alice")
    if took > LOGIN_WITHIN:
        raise AssertionError(
            f"the session started {took:.1f} s after Enter: greetd waited out the greeter"
        )
    print(
        f"[test] the right passphrase starts alice's session, {took:.1f} s after Enter"
    )
    env = (await desk.succeed("cat /tmp/session-env")).stdout.splitlines()
    if "GREETER_DEBUG=1" not in env:
        raise AssertionError("Debug mode was ticked, but the session lacks debugEnv")
    print("[test] the session has the debug environment")

    async def greeter_gone() -> list[tuple[str, str]] | None:
        now = await sessions(desk)
        return None if any(kind == "greeter" for _, kind in now) else now

    now = await desk.until("the greeter's session ends", greeter_gone, timeout=30)
    if ("alice", "user") not in now:
        raise AssertionError(f"alice has no user session: {now}")
    left = set((await desk.succeed("ps -u greeter -o comm= || true")).stdout.split())
    if left - USER_MANAGER:
        raise AssertionError(f"greeter processes outlive the login: {sorted(left)}")
    await desk.screenshot("session")
    print(f"[test] the greeter's session ended; logind lists {now}")
