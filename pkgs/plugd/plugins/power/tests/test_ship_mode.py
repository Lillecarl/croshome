from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from dbus_fast import DBusError
from plugd.supervisor import Spec
from plugd.testing import call, daemon
from plugd_power import ERROR_REFUSED, INTERFACE
from plugd_power.uevent import Uevent
from test_power import FP4, POWER, power_plugin, write_tree

if TYPE_CHECKING:
    from pathlib import Path


def fake_systemctl(tmp_path: Path) -> tuple[Path, Path]:
    """A systemctl that records its arguments instead of acting."""
    log = tmp_path / "systemctl.log"
    program = tmp_path / "systemctl"
    program.write_text(f'#!/bin/sh\necho "$@" > {log}\n')
    program.chmod(0o755)
    return program, log


def settings(tmp_path: Path, sysfs: Path, systemctl: Path) -> dict[str, object]:
    return {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "systemctl": str(systemctl),
    }


async def test_ship_mode_arms_the_charger_then_powers_off(bus_address: str, tmp_path: Path) -> None:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    arm = sysfs / "pm7250b-charger" / "arm_ship_mode"
    arm.write_text("0\n")
    systemctl, log = fake_systemctl(tmp_path)
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs, systemctl))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        await call(client, *POWER, INTERFACE, "ShipMode")
    assert arm.read_text() == "1"
    assert log.read_text() == "poweroff\n"


async def test_ship_mode_is_refused_on_a_charger_without_it(bus_address: str, tmp_path: Path) -> None:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    systemctl, log = fake_systemctl(tmp_path)
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs, systemctl))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        with pytest.raises(DBusError) as refused:
            await call(client, *POWER, INTERFACE, "ShipMode")
        assert refused.value.type == ERROR_REFUSED
    assert not log.exists()
