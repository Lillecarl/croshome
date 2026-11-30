"""Domicile as greetd's login screen: refuse, then let alice in.

The screen is read by OCR. The greeter fills the user field first, so
"alice\\n" moves the focus to the passphrase. A wrong passphrase must show
the refusal and start nothing; the right one must start alice's session as a
user session, and greetd must then end every greeter process.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vivarium_runner import Machines

# A cold Chromium on a 2D card, its store over hostfs.
GREETER_UP = 300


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
    rc, _ = await desk.execute("test -e /tmp/session-started")
    if rc == 0:
        raise AssertionError("a wrong passphrase started the session")
    print("[test] a wrong passphrase is refused on screen, and nothing starts")

    await desk.send_chars("hunter2\n")
    started = (
        await desk.wait_until_succeeds("cat /tmp/session-started", timeout=60)
    ).strip()
    if started != "alice user":
        raise AssertionError(
            f"the session runs as {started!r}, not alice's user session"
        )
    print("[test] the right passphrase starts alice's session")

    # greetd terms the greeter 5 s after start_session and kills it at 10 s.
    await desk.wait_until_fails("pgrep -u greeter", timeout=30)
    await desk.screenshot("session")
    print("[test] no greeter process is left")
