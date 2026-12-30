"""An Android app on the phone's desk: the first one starts Android, and the
shell's keyboard types into it.

Every step is a touch on the guest's touchscreen. Android says where its
elements are inside its window, and the shell where that window is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from domicile_phone import Phone
from vivarium_runner import MachineError
from waydroid_ui import bounds, find, named, saw

if TYPE_CHECKING:
    from domicile_phone import Box
    from vivarium_runner import Machines


async def test(vms: Machines) -> None:
    if vms.previous.get("phone") == "passed":
        vms.skip("Android's kept data has the answers to its first questions")
    vm = vms.phone
    phone = Phone(vm)

    async def element(name: str) -> Box:
        return bounds(await named(vm, name))

    try:
        contacts = await phone.open_app(
            "Contacts", android=True, find=element, timeout=180
        )
    except MachineError as error:
        error.add_note(await saw(vm))
        raise
    await contacts.tap("Don’t allow")
    await contacts.tap("Create new contact")
    await contacts.tap("CANCEL")
    await contacts.tap("First name")
    await phone.type_text("åsa")
    await find(vm, text="åsa", **{"class": "android.widget.EditText"})
    await vm.screen.screenshot("contacts")
