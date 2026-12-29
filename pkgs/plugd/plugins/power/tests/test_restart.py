"""Charge control across a restart or a kill (croshome#43)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
from plugd.supervisor import Spec
from plugd.testing import call, daemon
from plugd_power import INTERFACE
from plugd_power.limit import Behaviour, active
from plugd_power.uevent import Uevent
from test_guards import until
from test_power import FP4, POWER, get, power_plugin, write_tree

if TYPE_CHECKING:
    from pathlib import Path

CHARGER = "pm7250b-charger"
DISCHARGING = "auto inhibit-charge [force-discharge]\n"
INHIBITED = "auto [inhibit-charge] force-discharge\n"
CHARGING = "[auto] inhibit-charge force-discharge\n"


def tree(tmp_path: Path, behaviour: str) -> tuple[Path, Path]:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    control = sysfs / CHARGER / "charge_behaviour"
    control.write_text(behaviour)
    return sysfs, control


def spec(tmp_path: Path, sysfs: Path, **extra: object) -> Spec:
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {"sysfs": str(sysfs), "backlight": str(tmp_path / "none"), "interval": 3600.0, **extra}
    return Spec("power", power_plugin(receive), settings)


async def test_a_discharge_run_goes_on_after_a_restart(bus_address: str, tmp_path: Path) -> None:
    sysfs, control = tree(tmp_path, CHARGING)
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs)]) as (_sup, client):
        await call(client, *POWER, INTERFACE, "Discharge", "d", [4.0])
        assert control.read_text() == "force-discharge"
    # plugd's stop hands charging back.
    assert control.read_text() == "auto"
    control.write_text(CHARGING)
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs)]) as (_sup, client):
        await until(lambda: control.read_text() == "force-discharge")
        assert await get(client, "DischargeFloor") == 4.0


async def test_a_finished_discharge_run_does_not_come_back(bus_address: str, tmp_path: Path) -> None:
    sysfs, control = tree(tmp_path, CHARGING)
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs)]) as (_sup, client):
        await call(client, *POWER, INTERFACE, "Discharge", "d", [4.0])
        control.write_text(DISCHARGING)
        write_tree(sysfs, {"qcom_qg": {"voltage_now": "3990000"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert await get(client, "DischargeFloor") == 0.0
    write_tree(sysfs, FP4)
    control.write_text(CHARGING)
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs)]) as (_sup, client):
        await call(client, *POWER, INTERFACE, "Supplies")
        assert await get(client, "DischargeFloor") == 0.0
        assert control.read_text() == CHARGING


async def test_a_force_discharge_left_by_a_killed_plugd_charges_again_at_start(
    bus_address: str, tmp_path: Path
) -> None:
    sysfs, control = tree(tmp_path, DISCHARGING)
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs)]) as (_sup, _client):
        await until(lambda: control.read_text() == "auto")


async def test_an_inhibit_left_by_a_killed_plugd_charges_again_at_start(bus_address: str, tmp_path: Path) -> None:
    sysfs, control = tree(tmp_path, INHIBITED)
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs)]) as (_sup, _client):
        await until(lambda: control.read_text() == "auto")


async def test_above_the_limit_a_left_inhibit_stays(bus_address: str, tmp_path: Path) -> None:
    # FP4's tree reads 87 %: the limit rests the battery again at once.
    sysfs, control = tree(tmp_path, INHIBITED)
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs, charge_limit=80.0)]) as (
        _sup,
        client,
    ):
        await call(client, *POWER, INTERFACE, "Supplies")
        assert active(f"[{control.read_text().strip()}]") is Behaviour.INHIBIT_CHARGE


async def test_a_battery_the_limit_rests_still_rests_after_a_restart_inside_the_band(
    bus_address: str, tmp_path: Path
) -> None:
    sysfs, control = tree(tmp_path, CHARGING)
    write_tree(sysfs, {"qcom_qg": {"capacity": "81"}})
    limited = {"charge_limit": 80.0, "charge_resume": 75.0}
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs, **limited)]) as (_sup, _client):
        await until(lambda: control.read_text() == "inhibit-charge")
    # A clean stop charges again; resting settles inside the band.
    assert control.read_text() == "auto"
    control.write_text(CHARGING)
    write_tree(sysfs, {"qcom_qg": {"capacity": "78"}})
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs, **limited)]) as (_sup, _client):
        await until(lambda: control.read_text() == "inhibit-charge")


async def test_inside_the_band_with_no_hold_kept_the_battery_charges(bus_address: str, tmp_path: Path) -> None:
    sysfs, control = tree(tmp_path, CHARGING)
    write_tree(sysfs, {"qcom_qg": {"capacity": "78"}})
    limited = {"charge_limit": 80.0, "charge_resume": 75.0}
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs, **limited)]) as (_sup, client):
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == CHARGING
