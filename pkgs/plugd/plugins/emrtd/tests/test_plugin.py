"""The plugin on a private bus, beside a stand-in nfc plugin that serves the simulated chip."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from chip import Chip
from dbus_fast import DBusError, Variant
from dbus_fast.annotations import DBusBytes, DBusDict, DBusDouble
from dbus_fast.service import ServiceInterface, dbus_method
from pki import DAY, DG1, DG2, DG7, DG14, Country
from plugd_emrtd import ERROR_FAILED, ERROR_WRONG_CAN, ERROR_WRONG_MRZ, INTERFACE, Emrtd
from plugd_emrtd.pace import Password
from test_document import COM, FILES, SOD
from test_ocr import SPECIMEN, SPECIMEN_CAN

from plugd import Context, NoReply, Plugin
from plugd.plugin import bus_name, object_path
from plugd.supervisor import Spec
from plugd.testing import call, daemon

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.anyio

EMRTD = (bus_name("emrtd"), object_path("emrtd"), INTERFACE)
OFFLINE = {"cscas": "/nonexistent", "crl_url": ""}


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
            reader.chip.power_up()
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
    specs = [Spec("nfc", nfc_plugin(reader)), Spec("emrtd", Emrtd, OFFLINE)]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        [result] = await call(client, *EMRTD, "ReadDocument", "as", [["111111", "123456"]])
    assert isinstance(result, dict)
    assert result["can"].value == "123456"
    assert result["files"].value["EF.SOD"] == SOD
    assert (reader.acquired, reader.holder) == (1, False)
    verdict = result["verdict"].value
    assert verdict["result"].value == "invalid"
    assert list(verdict["checks"].value[0][:2]) == ["security-object", "fail"]


async def test_a_wrong_can_releases_the_reader(bus_address: str, tmp_path: Path) -> None:
    reader = Reader(Chip("123456", FILES))
    specs = [Spec("nfc", nfc_plugin(reader)), Spec("emrtd", Emrtd, OFFLINE)]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        with pytest.raises(DBusError) as caught:
            await call(client, *EMRTD, "ReadDocument", "as", [["000000"]])
    assert caught.value.type == ERROR_WRONG_CAN
    assert not reader.holder


async def test_find_can_answers_with_candidates(bus_address: str, tmp_path: Path) -> None:
    reader = Reader(Chip("123456", FILES))
    specs = [Spec("nfc", nfc_plugin(reader)), Spec("emrtd", Emrtd, OFFLINE)]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        [candidates] = await call(client, *EMRTD, "FindCan", "ay", [SPECIMEN.read_bytes()])
    assert isinstance(candidates, list)
    assert candidates[:1] == [SPECIMEN_CAN]


def genuine_chip(country: Country) -> Chip:
    sod = country.sod(groups={1: DG1, 2: DG2, 7: DG7, 14: DG14}).der()
    return Chip("123456", {0x011E: COM, 0x0101: DG1, 0x0102: DG2, 0x0107: DG7, 0x010E: DG14, 0x011D: sod})


async def test_read_document_verifies_against_the_cscas_and_caches_the_crl(bus_address: str, tmp_path: Path) -> None:
    country = Country()
    cscas = tmp_path / "cscas"
    cscas.mkdir()
    (cscas / "csca.der").write_bytes(country.csca.der)
    crl = tmp_path / "swe.crl"
    # The plugin verifies at the wall clock's time, not at pki.NOW.
    now = datetime.datetime.now(datetime.UTC)
    crl.write_bytes(country.csca.crl(last=now - DAY, next_=now + 30 * DAY))
    settings = {"cscas": str(cscas), "crl_url": crl.as_uri(), "crl_refresh_hours": 0.0}
    reader = Reader(genuine_chip(country))
    specs = [Spec("nfc", nfc_plugin(reader)), Spec("emrtd", Emrtd, settings)]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        [first] = await call(client, *EMRTD, "ReadDocument", "as", [["123456"]])
        crl.unlink()
        [second] = await call(client, *EMRTD, "ReadDocument", "as", [["123456"]])
    for result in (first, second):
        assert isinstance(result, dict)
        verdict = result["verdict"].value
        assert [c[1] for c in verdict["checks"].value] == ["pass"] * 8, verdict["checks"].value
        assert list(verdict["checks"].value[-1][:2]) == ["chip", "pass"]
        assert verdict["result"].value == "valid"
        assert verdict["issuer"].value == "CN=CSCA,C=UT"
        holder = {key: variant.value for key, variant in result["holder"].value.items()}
        assert (holder["surname"], holder["given_names"], holder["birth"]) == ("ERIKSSON", "ANNA MARIA", "1974-08-12")
        assert "personal_number" not in holder
        assert holder["face"].startswith(b"\xff\xd8\xff")
        assert holder["signature"].startswith(b"\xff\xd8\xff")


async def test_without_a_revocation_list_the_verdict_is_incomplete(bus_address: str, tmp_path: Path) -> None:
    country = Country()
    cscas = tmp_path / "cscas"
    cscas.mkdir()
    (cscas / "csca.der").write_bytes(country.csca.der)
    settings = {"cscas": str(cscas), "crl_url": (tmp_path / "absent.crl").as_uri()}
    specs = [Spec("nfc", nfc_plugin(Reader(genuine_chip(country)))), Spec("emrtd", Emrtd, settings)]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        [result] = await call(client, *EMRTD, "ReadDocument", "as", [["123456"]])
    assert isinstance(result, dict)
    verdict = result["verdict"].value
    assert verdict["result"].value == "incomplete"
    assert [list(c[:2]) for c in verdict["checks"].value][-2:] == [["revocation", "skipped"], ["chip", "pass"]]


async def test_read_document_mrz_opens_a_bac_chip(bus_address: str, tmp_path: Path) -> None:
    reader = Reader(Chip(Password.mrz("L898902C", "690806", "940623"), FILES, pace=False))
    specs = [Spec("nfc", nfc_plugin(reader)), Spec("emrtd", Emrtd, OFFLINE)]
    candidates = [["L898902C", "690806", "950623"], ["l898902c", "690806", "940623"]]
    async with daemon(bus_address, tmp_path, specs) as (_sup, client):
        [result] = await call(client, *EMRTD, "ReadDocumentMrz", "a(sss)", [candidates])
        with pytest.raises(DBusError) as wrong:
            await call(client, *EMRTD, "ReadDocumentMrz", "a(sss)", [candidates[:1]])
        with pytest.raises(DBusError) as malformed:
            await call(client, *EMRTD, "ReadDocumentMrz", "a(sss)", [[["L898902C", "1969-08-06", "940623"]]])
    assert isinstance(result, dict)
    assert list(result["mrz"].value) == candidates[1]
    assert result["files"].value["EF.SOD"] == SOD
    holder = result["holder"].value
    assert holder["issuer"].value == "SWE"
    assert "face" not in holder
    assert wrong.value.type == ERROR_WRONG_MRZ
    assert malformed.value.type == ERROR_FAILED
    assert (reader.acquired, reader.holder) == (2, False)
