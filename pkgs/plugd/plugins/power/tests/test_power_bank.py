from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from dbus_fast import DBusError
from plugd.supervisor import Spec
from plugd.testing import call, daemon
from plugd_power import ERROR_REFUSED, INTERFACE
from plugd_power.uevent import Uevent
from test_guards import guarded_tree
from test_power import POWER, get, power_plugin, write_tree

if TYPE_CHECKING:
    from pathlib import Path


def port(tmp_path: Path) -> Path:
    control = tmp_path / "typec" / "port0" / "port_type"
    control.parent.mkdir(parents=True)
    control.write_text("[dual] source sink\n")
    return control


def settings(tmp_path: Path, sysfs: Path, **extra: object) -> dict[str, object]:
    return {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "typec": str(tmp_path / "typec"),
        "power_bank_port": "port0",
        "power_bank_floor": 20.0,
        "replug_hold": 0.01,
        **extra,
    }


async def test_power_bank_mode_supplies_power_and_stops_at_the_floor(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    control = port(tmp_path)
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        assert await get(client, "PowerBank") is False
        await call(client, *POWER, INTERFACE, "StartPowerBank")
        assert control.read_text() == "source"
        assert await get(client, "PowerBank") is True
        write_tree(sysfs, {"qcom_qg": {"capacity": "19"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "sink"
        assert await get(client, "PowerBank") is False


async def test_power_bank_mode_stops_when_hot_on_request_and_with_plugd(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    control = port(tmp_path)
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs, heat_guard=True))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        await call(client, *POWER, INTERFACE, "StartPowerBank")
        write_tree(sysfs, {"qcom_qg": {"temp": "470"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "sink"
        assert await get(client, "PowerBank") is False
        with pytest.raises(DBusError) as refused:
            await call(client, *POWER, INTERFACE, "StartPowerBank")
        assert refused.value.type == ERROR_REFUSED

        write_tree(sysfs, {"qcom_qg": {"temp": "300"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        await call(client, *POWER, INTERFACE, "StartPowerBank")
        assert control.read_text() == "source"
        await call(client, *POWER, INTERFACE, "StopPowerBank")
        assert control.read_text() == "sink"

        await call(client, *POWER, INTERFACE, "StartPowerBank")
        assert control.read_text() == "source"
    assert control.read_text() == "sink"


async def test_power_bank_mode_needs_a_port_and_a_charge_above_the_floor(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    control = port(tmp_path)
    write_tree(sysfs, {"qcom_qg": {"capacity": "15"}})
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        with pytest.raises(DBusError) as refused:
            await call(client, *POWER, INTERFACE, "StartPowerBank")
        assert refused.value.type == ERROR_REFUSED
        assert control.read_text() == "[dual] source sink\n"

    no_port = settings(tmp_path, sysfs, power_bank_port="")
    async with daemon(bus_address, tmp_path / "state2", [Spec("power", power_plugin(receive), no_port)]) as (
        _sup,
        client,
    ):
        with pytest.raises(DBusError) as refused:
            await call(client, *POWER, INTERFACE, "StartPowerBank")
        assert refused.value.type == ERROR_REFUSED


async def test_replugging_marks_plugds_own_port_writes_for_one_hold(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    control = port(tmp_path)
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs, replug_hold=0.3))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        await call(client, *POWER, INTERFACE, "Supplies")
        assert await get(client, "Replugging") is False
        await call(client, *POWER, INTERFACE, "SetPortMode", "s", ["sink"])
        assert await get(client, "Replugging") is True
        with anyio.fail_after(5):
            while await get(client, "Replugging"):  # noqa: ASYNC110
                # The hold ends on plugd's own timer; nothing signals the test.
                await anyio.sleep(0.05)
        # The port has the type asked for: tcpm cycles nothing, so no mark.
        control.write_text("dual source [sink]\n")
        await call(client, *POWER, INTERFACE, "SetPortMode", "s", ["sink"])
        assert await get(client, "Replugging") is False


async def test_the_port_receives_only_until_another_mode_is_chosen(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    control = port(tmp_path)
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        assert await get(client, "PortMode") == "sink"
        await call(client, *POWER, INTERFACE, "SetPortMode", "s", ["dual"])
        assert control.read_text() == "dual"
        assert await get(client, "PortMode") == "dual"

        # Power bank mode ends in the mode chosen before it.
        await call(client, *POWER, INTERFACE, "SetPortMode", "s", ["source"])
        assert control.read_text() == "source"
        assert await get(client, "PortMode") == "source"
        assert await get(client, "PowerBank") is True
        await call(client, *POWER, INTERFACE, "StopPowerBank")
        assert control.read_text() == "dual"

        # Leaving power bank mode for receive only.
        await call(client, *POWER, INTERFACE, "SetPortMode", "s", ["source"])
        await call(client, *POWER, INTERFACE, "SetPortMode", "s", ["sink"])
        assert control.read_text() == "sink"
        assert await get(client, "PortMode") == "sink"
        assert await get(client, "PowerBank") is False

        with pytest.raises(DBusError) as refused:
            await call(client, *POWER, INTERFACE, "SetPortMode", "s", ["both"])
        assert refused.value.type == ERROR_REFUSED


async def test_power_bank_mode_stops_when_the_partner_leaves(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    control = port(tmp_path)
    partner = tmp_path / "typec" / "port0-partner"
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        await call(client, *POWER, INTERFACE, "StartPowerBank")
        # Nothing on the cable yet: the mode waits for one.
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "source"
        partner.mkdir()
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "source"
        partner.rmdir()
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "sink"
        assert await get(client, "PowerBank") is False
