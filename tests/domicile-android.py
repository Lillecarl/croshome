"""An Android app on the phone's desk: the first one starts Android, and the
shell's keyboard types into it.

Every step is a touch on the guest's touchscreen. Android says where its
elements are inside its window, and the shell where that window is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from domicile_desk import Desk
from waydroid_ui import bounds, find, saw

if TYPE_CHECKING:
    from vivarium_runner import Machines

CONTACTS = "waydroid.com.android.contacts"


async def tap(desk: Desk, role: str, name: str, first: bool = False) -> None:
    await desk.vm.touch.tap(*(await desk.wait(role, name, first=first)).at)


async def tap_android(desk: Desk, **wanted: str) -> None:
    left, top, right, bottom = bounds(await find(desk.vm, **wanted))
    window = await desk.front()
    await desk.vm.touch.tap(
        window.x + (left + right) / 2, window.y + (top + bottom) / 2
    )


async def test(vms: Machines) -> None:
    if vms.previous.get("phone") == "passed":
        vms.skip("Android's kept data has the answers to its first questions")
    phone = vms.phone
    desk = Desk(phone)
    await desk.ready()
    await desk.shows("home", lambda s: s["home"])

    await tap(desk, "button", "All apps")
    await desk.shows("the drawer open", lambda s: s["drawer"] == 1)
    await tap(desk, "button", "Android app Contacts", first=True)

    # By name: Android's boot animation can have a window first.
    async def opened() -> bool | None:
        windows = await desk.windows()
        return [window["app"] for window in windows] == [CONTACTS] or None

    async def evidence() -> str:
        return f"{await desk.windows()}\n{await saw(phone)}"

    await phone.until(
        "Contacts, once Android has started", opened, 180, evidence=evidence
    )

    await tap_android(desk, text="Don’t allow")
    await tap_android(desk, **{"content-desc": "Create new contact"})
    await tap_android(desk, text="CANCEL")
    await tap_android(desk, text="First name")
    for key in "åsa":
        await tap(desk, "button", key)
    await find(phone, text="åsa", **{"class": "android.widget.EditText"})
    await phone.screen.screenshot("contacts")
