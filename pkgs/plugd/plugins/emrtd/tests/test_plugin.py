"""The plugin on a private bus, beside a stand-in nfc plugin that serves the simulated chip."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from chip import Chip
from dbus_fast import DBusError, Variant
from dbus_fast.annotations import DBusBytes, DBusDict, DBusDouble
from dbus_fast.service import ServiceInterface, dbus_method
from plugd_emrtd import ERROR_WRONG_CAN, INTERFACE, Emrtd
from test_document import FILES, SOD
from test_ocr import SPECIMEN, SPECIMEN_CAN

from plugd import Context, NoReply, Plugin
from plugd.plugin import bus_name, object_path
from plugd.supervisor import Spec
from plugd.testing import call, daemon

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.anyio

EMRTD = (bus_name("emrtd"), object_path("emrtd"), INTERFACE)


@dataclass
class Reader:
    chip: Chip
    holder: bool = False
    acquired: int = 0


def nfc_plugin(reader: Reader) -> type[Plugin]:
    class Nfc1(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("dev.lillecarl.plugd.Nfc1")

        @dbus_method(name="Acquire")
        async def acquire(self) -> NoReply:
            reader.holder = True
            reader.acquired += 1

        @dbus_method(name="Release")
        async def release(self) -> NoReply:
            reader.holder = False

        @dbus_method(name="Poll")
        async def poll(self, seconds: DBusDouble) -> DBusDict:
            return {"uid": Variant("ay", b"\x08\x01\x02\x03")}

        @dbus_method(name="Transceive")
        async def transceive(self, apdu: DBusBytes) -> DBusBytes:
            if not reader.holder:
                raise DBusError("dev.lillecarl.plugd.Nfc1.Error.NotHolder", "not the holder")
            return await reader.chip(bytes(apdu))

    class FakeNfc(Plugin):
        def __init__(self, ctx: Context) -> None:
            super().__init__(ctx)
            ctx.export(Nfc1())

    return FakeNfc


async def test_read_document_tries_the_candidates_and_returns_the_files(bus_address: str, tmp_path: Path) -> None:
    reader = Reader(Chip("123456", FILES))
    specs = [Spec("nfc", nfc_plugin(reader)), Spec("emrtd", Emrtd)]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        [result] = await call(client, *EMRTD, "ReadDocument", "as", [["111111", "123456"]])
    assert isinstance(result, dict)
    assert result["can"].value == "123456"
    assert result["files"].value["EF.SOD"] == SOD
    assert (reader.acquired, reader.holder) == (1, False)


async def test_a_wrong_can_releases_the_reader(bus_address: str, tmp_path: Path) -> None:
    reader = Reader(Chip("123456", FILES))
    specs = [Spec("nfc", nfc_plugin(reader)), Spec("emrtd", Emrtd)]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        with pytest.raises(DBusError) as caught:
            await call(client, *EMRTD, "ReadDocument", "as", [["000000"]])
    assert caught.value.type == ERROR_WRONG_CAN
    assert not reader.holder


async def test_find_can_answers_with_candidates(bus_address: str, tmp_path: Path) -> None:
    reader = Reader(Chip("123456", FILES))
    specs = [Spec("nfc", nfc_plugin(reader)), Spec("emrtd", Emrtd)]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        [candidates] = await call(client, *EMRTD, "FindCan", "ay", [SPECIMEN.read_bytes()])
    assert isinstance(candidates, list)
    assert candidates[:1] == [SPECIMEN_CAN]
