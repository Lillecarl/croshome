from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from dbus_fast import DBusError, Variant
from plugd.plugin import bus_name, object_path
from plugd.supervisor import Spec
from plugd.testing import call, daemon
from plugd_haptics import EV_FF, FF_GAIN, INPUT_EVENT, INTERFACE, Haptics, gain_event

if TYPE_CHECKING:
    from pathlib import Path

    from dbus_fast.aio import MessageBus

HAPTICS = (bus_name("haptics"), object_path("haptics"))


def devices(tmp_path: Path) -> dict[str, object]:
    """An input class with a touchscreen at event1 and the motor at event2."""
    for event, name in (("event1", "fts_ts"), ("event2", "aw8695-haptics")):
        named = tmp_path / "class" / event / "device" / "name"
        named.parent.mkdir(parents=True)
        named.write_text(f"{name}\n")
    (tmp_path / "dev").mkdir()
    return {"input_class": str(tmp_path / "class"), "dev": str(tmp_path / "dev")}


async def restarted_gain(tmp_path: Path) -> int:
    # The plugin writes the kept strength from its run task; a file gives no
    # word when it is written, so the test looks until it is there.
    with anyio.fail_after(5):
        while not (tmp_path / "dev" / "event2").exists():  # noqa: ASYNC110 - a file has no event to wait on
            await anyio.sleep(0.01)
    return written_gain(tmp_path)


def written_gain(tmp_path: Path) -> int:
    _sec, _usec, kind, code, value = INPUT_EVENT.unpack(
        (tmp_path / "dev" / "event2").read_bytes()
    )
    assert (kind, code) == (EV_FF, FF_GAIN)
    return value


async def strength(client: MessageBus) -> int:
    [value] = await call(
        client,
        *HAPTICS,
        "org.freedesktop.DBus.Properties",
        "Get",
        "ss",
        [INTERFACE, "Strength"],
    )
    assert isinstance(value, Variant)
    assert isinstance(value.value, int)
    return value.value


def test_a_percentage_is_that_share_of_full_gain() -> None:
    assert INPUT_EVENT.size == 24
    assert INPUT_EVENT.unpack(gain_event(100))[4] == 0xFFFF
    assert INPUT_EVENT.unpack(gain_event(50))[4] == 0x8000
    assert INPUT_EVENT.unpack(gain_event(0))[4] == 0


async def test_the_strength_reaches_the_motor_and_outlives_a_restart(
    bus_address: str, tmp_path: Path
) -> None:
    settings = devices(tmp_path)
    spec = Spec("haptics", Haptics, settings)
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        assert await strength(client) == 100
        await call(client, *HAPTICS, INTERFACE, "SetStrength", "u", [40])
        assert await strength(client) == 40
        assert written_gain(tmp_path) == round(0xFFFF * 0.4)
        assert not (tmp_path / "dev" / "event1").exists()
    (tmp_path / "dev" / "event2").unlink()
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        assert await restarted_gain(tmp_path) == round(0xFFFF * 0.4)
        assert await strength(client) == 40


async def test_over_full_strength_is_refused(bus_address: str, tmp_path: Path) -> None:
    spec = Spec("haptics", Haptics, devices(tmp_path))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        with pytest.raises(DBusError):
            await call(client, *HAPTICS, INTERFACE, "SetStrength", "u", [101])
        assert await strength(client) == 100
