from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import anyio
import pytest
from dbus_fast import DBusError
from plugd_nfc import ERROR_BUSY, ERROR_NO_TAG, ERROR_NOT_HOLDER, INTERFACE, Nfc
from plugd_nfc.nci import Controller
from transcript import CARD_UID, SELECT_EMRTD, SELECT_ISO_DEP, FakeController

from plugd.bus import Scope, connect
from plugd.plugin import bus_name, object_path
from plugd.supervisor import Spec
from plugd.testing import call, daemon

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from dbus_fast.aio import MessageBus
    from plugd_nfc.android import Android

pytestmark = pytest.mark.anyio

NFC = (bus_name("nfc"), object_path("nfc"), INTERFACE)


class FakeAndroid:
    def __init__(self) -> None:
        self.nfc_on = True
        self.calls: list[str] = []

    async def disable_nfc(self) -> bool:
        self.calls.append("disable")
        was_on, self.nfc_on = self.nfc_on, False
        return was_on

    async def enable_nfc(self) -> None:
        self.calls.append("enable")
        self.nfc_on = True


@asynccontextmanager
async def fake_controller(*, card_present: bool = True, two_protocols: bool = False) -> AsyncIterator[FakeController]:
    fake = FakeController(card_present=card_present, two_protocols=two_protocols)
    try:
        async with anyio.create_task_group() as tg:
            tg.start_soon(fake.run)
            yield fake
            tg.cancel_scope.cancel()
    finally:
        fake.close()
    assert fake.unexpected == []


async def test_the_controller_reads_the_card() -> None:
    async with fake_controller() as fake:
        controller = Controller(fake.fd())
        await controller.start()
        assert controller.manufacturer == 0x02
        with anyio.fail_after(5):
            tag = await controller.poll()
        assert tag.uid == CARD_UID
        assert tag.protocol == 0x04
        assert await controller.transceive(SELECT_EMRTD) == bytes.fromhex("9000")
        await controller.idle()


async def test_a_card_with_two_protocols_is_selected_as_iso_dep() -> None:
    async with fake_controller(two_protocols=True) as fake:
        controller = Controller(fake.fd())
        await controller.start()
        with anyio.fail_after(5):
            tag = await controller.poll()
        assert fake.received[-1] == SELECT_ISO_DEP
        assert tag.protocol == 0x04


async def test_a_cancelled_poll_leaves_the_controller_idle() -> None:
    async with fake_controller(card_present=False) as fake:
        controller = Controller(fake.fd())
        await controller.start()
        with anyio.move_on_after(0.2):
            await controller.poll()
        assert fake.received[-1] == "21060100"


def nfc_plugin(fake: FakeController, android: Android) -> type[Nfc]:
    class TestNfc(Nfc):
        def _android_for(self, config: Nfc.Config) -> Android:
            return android

        async def _open(self) -> int:
            return fake.fd()

    return TestNfc


async def test_the_holder_reads_a_card_and_android_gets_it_back(bus_address: str, tmp_path: Path) -> None:
    android = FakeAndroid()
    async with (
        fake_controller() as fake,
        daemon(bus_address, tmp_path, [Spec("nfc", nfc_plugin(fake, android))]) as (
            _sup,
            client,
        ),
    ):
        await call(client, *NFC, "Acquire")
        assert android.calls == ["disable"]
        [tag] = await call(client, *NFC, "Poll", "d", [5.0])
        assert isinstance(tag, dict)
        assert tag["uid"].value == CARD_UID
        [answer] = await call(client, *NFC, "Transceive", "ay", [SELECT_EMRTD])
        assert answer == bytes.fromhex("9000")
        await call(client, *NFC, "Release")
        assert android.calls == ["disable", "enable"]
        assert android.nfc_on


async def test_a_second_client_waits_and_a_departed_holder_releases(bus_address: str, tmp_path: Path) -> None:
    android = FakeAndroid()
    async with (
        fake_controller() as fake,
        daemon(bus_address, tmp_path, [Spec("nfc", nfc_plugin(fake, android))]) as (
            _sup,
            client,
        ),
    ):
        holder: MessageBus
        async with connect(Scope.SESSION, bus_address) as holder:
            await call(holder, *NFC, "Acquire")
            with pytest.raises(DBusError) as busy:
                await call(client, *NFC, "Acquire")
            assert busy.value.type == ERROR_BUSY
            with pytest.raises(DBusError) as not_holder:
                await call(client, *NFC, "Transceive", "ay", [SELECT_EMRTD])
            assert not_holder.value.type == ERROR_NOT_HOLDER
        with anyio.fail_after(5):
            while android.calls != ["disable", "enable"]:  # noqa: ASYNC110
                # The release follows NameOwnerChanged inside the daemon; the
                # test sees only its effect.
                await anyio.sleep(0.02)
        await call(client, *NFC, "Acquire")


async def test_no_card_is_a_no_tag_error(bus_address: str, tmp_path: Path) -> None:
    android = FakeAndroid()
    async with (
        fake_controller(card_present=False) as fake,
        daemon(bus_address, tmp_path, [Spec("nfc", nfc_plugin(fake, android))]) as (_sup, client),
    ):
        await call(client, *NFC, "Acquire")
        with pytest.raises(DBusError) as error:
            await call(client, *NFC, "Poll", "d", [0.2])
        assert error.value.type == ERROR_NO_TAG
        assert fake.received[-1] == "21060100"


async def test_a_silent_holder_loses_the_reader(bus_address: str, tmp_path: Path) -> None:
    # An app's calls share the desktop's bus connection, so an app that closes
    # without Release leaves a holder that never leaves the bus.
    android = FakeAndroid()
    async with (
        fake_controller() as fake,
        daemon(bus_address, tmp_path, [Spec("nfc", nfc_plugin(fake, android), {"holder_idle": 0.3})]) as (
            _sup,
            client,
        ),
    ):
        await call(client, *NFC, "Acquire")
        assert android.calls == ["disable"]
        with anyio.fail_after(5):
            while android.calls != ["disable", "enable"]:  # noqa: ASYNC110
                # The release follows the idle timer inside the daemon.
                await anyio.sleep(0.02)
        with pytest.raises(DBusError) as not_holder:
            await call(client, *NFC, "Transceive", "ay", [SELECT_EMRTD])
        assert not_holder.value.type == ERROR_NOT_HOLDER


async def test_a_release_during_a_poll_ends_the_poll_first(bus_address: str, tmp_path: Path) -> None:
    android = FakeAndroid()
    async with (
        fake_controller(card_present=False) as fake,
        daemon(bus_address, tmp_path, [Spec("nfc", nfc_plugin(fake, android))]) as (_sup, client),
    ):
        await call(client, *NFC, "Acquire")
        errors: list[str] = []

        async def poll() -> None:
            try:
                await call(client, *NFC, "Poll", "d", [30.0])
            except DBusError as exc:
                errors.append(exc.type)

        with anyio.fail_after(2):
            async with anyio.create_task_group() as tg:
                tg.start_soon(poll)
                while "210303010001" not in fake.received:  # noqa: ASYNC110
                    # The poll reaches the fake through the daemon; the test sees only its command.
                    await anyio.sleep(0.01)
                await call(client, *NFC, "Release")
        assert errors == [ERROR_NOT_HOLDER]
        assert fake.received[-1] == "21060100"
        assert android.calls == ["disable", "enable"]
