"""Android's text fields reach the host's keyboard, and its text comes back."""

from __future__ import annotations

import json
import re
import shlex
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from vivarium_runner import Machine, Machines

USER: Final = "systemctl --user -M alice@"
ALICE: Final = (
    "runuser -u alice -- env XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-1"
)
FIELDS: Final = "/run/user/1000/fields.jsonl"
EDITS: Final = "/run/user/1000/edits"
KEYBOARD: Final = "org.croshome.keyboard/.HostKeyboard"
HEIGHT: Final = 400
PAD_HEIGHT: Final = 300
SCREEN: Final = 1170

# zwp_text_input_v3.content_purpose
PHONE, EMAIL, NAME, PASSWORD = 4, 6, 7, 8
# zwp_text_input_v3.change_cause
INPUT_METHOD = 0

INTRUDER: Final = """
import socket
s = socket.socket(socket.AF_UNIX)
s.settimeout(10)
s.connect("\\0waydroid.text_input")
print(s.recv(1))
"""


async def android(phone: Machine, command: str) -> str:
    # Its own /dev/null: `waydroid shell` reads the caller's stdin.
    done = await phone.succeed(
        f"waydroid shell -- sh -c {shlex.quote(command)} </dev/null"
    )
    return done.stdout.strip()


async def field(phone: Machine) -> dict[str, Any]:
    """The field as the host's keyboard last saw it."""
    lines = (await phone.files.read_text(FIELDS)).splitlines()
    return json.loads(lines[-1]) if lines else {"active": False}


async def wait_field(phone: Machine, what: str, **wanted: object) -> dict[str, Any]:
    async def check() -> dict[str, Any] | None:
        now = await field(phone)
        return now if wanted.items() <= now.items() else None

    async def last() -> str:
        return json.dumps(await field(phone))

    return await phone.until(what, check, 30, evidence=last)


async def nodes(phone: Machine) -> list[dict[str, str]]:
    # uiautomator reads EXTERNAL_STORAGE, which a shell of init's lacks.
    await android(
        phone, "EXTERNAL_STORAGE=/sdcard uiautomator dump /data/local/tmp/ui.xml"
    )
    xml = await android(phone, "cat /data/local/tmp/ui.xml")
    return [
        dict(re.findall(r'([\w-]+)="([^"]*)"', node))
        for node in re.findall("<node [^>]*>", xml)
    ]


async def find(phone: Machine, **wanted: str) -> dict[str, str]:
    """The first element on Android's screen with these attributes."""

    async def check() -> dict[str, str] | None:
        return next(
            (n for n in await nodes(phone) if wanted.items() <= n.items()), None
        )

    return await phone.until(f"an element {wanted}", check, 60)


async def content_bottom(phone: Machine) -> int:
    return bounds(await find(phone, **{"class": "android.widget.ScrollView"}))[3]


def bounds(node: dict[str, str]) -> tuple[int, int, int, int]:
    left, top, right, bottom = map(int, re.findall(r"\d+", node["bounds"]))
    return left, top, right, bottom


async def host_keyboard(phone: Machine, height: int, *, ends: int) -> None:
    """The host's keyboard is now this high, so the app must end there."""
    await android(phone, f"setprop waydroid.keyboard_height {height}")

    async def check() -> bool | None:
        return await content_bottom(phone) == ends or None

    await phone.until(f"an app that ends at {ends}", check, 30)


async def tap(phone: Machine, node: dict[str, str]) -> None:
    left, top, right, bottom = bounds(node)
    await android(phone, f"input tap {(left + right) // 2} {(top + bottom) // 2}")


async def edit(phone: Machine, **what: str | int) -> None:
    await phone.succeed(f"printf '%s\\n' {shlex.quote(json.dumps(what))} > {EDITS}")


async def test(vms: Machines) -> None:
    phone = vms.phone
    await phone.units.wait("waydroid-container.service")
    await phone.wait_until_succeeds("test -S /run/user/1000/wayland-1", timeout=60)
    await phone.succeed(f"{USER} start input-method waydroid-session")
    await phone.wait_until_succeeds(
        "waydroid shell getprop sys.boot_completed </dev/null | grep -x 1", timeout=300
    )
    await phone.wait_until_succeeds(
        "waydroid shell settings get secure default_input_method </dev/null"
        f" | grep -xF {KEYBOARD}",
        timeout=60,
    )
    await phone.succeed(
        f"{ALICE} timeout 60 waydroid show-full-ui </dev/null >/dev/null 2>&1"
    )
    await android(
        phone,
        "am start -W -a android.intent.action.INSERT -t vnd.android.cursor.dir/contact",
    )
    await tap(phone, await find(phone, text="CANCEL"))

    first = await find(phone, text="First name")
    whole = await content_bottom(phone)
    await tap(phone, first)
    await wait_field(
        phone, "a name field", active=True, purpose=NAME, text="", cursor=0
    )
    await host_keyboard(phone, HEIGHT, ends=SCREEN - HEIGHT)
    await phone.succeed(f"{ALICE} grim /artifacts/field.png")

    # Offsets are bytes to the host and UTF-16 units to Android.
    await edit(phone, commit="Åsa 😀!")
    await wait_field(
        phone, "the typed text", text="Åsa 😀!", cursor=10, cause=INPUT_METHOD
    )
    await edit(phone, before=5)
    await wait_field(phone, "the emoji's end", text="Åsa ", cursor=5)
    await edit(phone, preedit="Ö")
    await wait_field(phone, "text in composition", text="Åsa Ö")
    await edit(phone, preedit="Öb")
    await wait_field(phone, "a longer composition", text="Åsa Öb")
    await edit(phone, commit="Öberg")
    await wait_field(phone, "the word in its place", text="Åsa Öberg")
    await find(phone, text="Åsa Öberg")

    # The host's keyboard changes under an open field.
    await host_keyboard(phone, PAD_HEIGHT, ends=SCREEN - PAD_HEIGHT)
    await host_keyboard(phone, 0, ends=whole)

    # The host's keyboard is hidden: a tap on the open field ends it and opens it again.
    before = (await field(phone))["serial"]
    told = len((await phone.files.read_text(FIELDS)).splitlines())
    await tap(phone, await find(phone, text="Åsa Öberg"))

    async def asked() -> bool | None:
        now = await field(phone)
        return (now["active"] and now["serial"] > before) or None

    await phone.until("the field again", asked, 30)
    since = (await phone.files.read_text(FIELDS)).splitlines()[told:]
    if all(json.loads(line)["active"] for line in since):
        raise AssertionError("the field did not end first")
    if await content_bottom(phone) != SCREEN - PAD_HEIGHT:
        raise AssertionError("the app did not make room again")

    await tap(phone, await find(phone, text="Phone"))
    await wait_field(phone, "a phone field", active=True, purpose=PHONE)
    await tap(phone, await find(phone, text="Email"))
    await wait_field(phone, "an email field", active=True, purpose=EMAIL)

    await android(phone, "input keyevent BACK")
    await wait_field(phone, "no field", active=False)
    if await content_bottom(phone) != whole:
        raise AssertionError("the app did not take the room back")

    await android(phone, "am start -W -a android.app.action.SET_NEW_PASSWORD")
    await tap(phone, await find(phone, text="Password"))
    await wait_field(
        phone, "a password field", active=True, purpose=PASSWORD, text=None
    )
    await edit(phone, commit="hunter2")
    await find(phone, password="true", text="•••••••")

    # hwcomposer keeps typed text from every uid but Android's system user.
    container = (
        await phone.succeed("lxc-info -P /var/lib/waydroid/lxc -n waydroid -pH")
    ).stdout
    refused = await phone.succeed(
        f"nsenter --target {container.strip()} --net setpriv --reuid 1234 --clear-groups"
        f" python3 -c {shlex.quote(INTRUDER)}"
    )
    if refused.stdout.strip() != "b''":
        raise AssertionError(f"a stranger was served: {refused.stdout}")
    await wait_field(phone, "the field after a stranger", active=True, purpose=PASSWORD)
