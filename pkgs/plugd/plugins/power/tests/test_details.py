from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from plugd.supervisor import Spec
from plugd.testing import daemon
from plugd_power.details import BatteryMode, battery_mode, details
from plugd_power.limit import Behaviour
from plugd_power.supply import Supply
from plugd_power.uevent import Uevent
from test_guards import CHARGER, PD, guarded_tree
from test_power import FP4, get, power_plugin, write_tree

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.anyio


def test_the_battery_mode_names_supplying_draining_resting_and_charging() -> None:
    assert battery_mode(-500, Behaviour.AUTO, power_bank=True) is BatteryMode.SUPPLYING
    assert battery_mode(-500, Behaviour.FORCE_DISCHARGE, power_bank=False) is BatteryMode.DRAINING
    assert battery_mode(0, Behaviour.INHIBIT_CHARGE, power_bank=False) is BatteryMode.RESTING
    assert battery_mode(900_000, Behaviour.AUTO, power_bank=False) is BatteryMode.CHARGING
    assert battery_mode(-80_000, None, power_bank=False) is BatteryMode.DISCHARGING


def test_details_estimates_the_charge_and_reads_the_pd_contract() -> None:
    battery = Supply("qcom_qg", {**FP4["qcom_qg"], "charge_full": "3916000"})
    charger = Supply(CHARGER, {**FP4[CHARGER], "charge_behaviour": "[auto] inhibit-charge force-discharge"})
    pd = Supply(PD, {**FP4[PD], "online": "2", "voltage_now": "8600000", "usb_type": "C PD [PD_PPS]"})
    values = details(battery, charger, pd, power_bank=False, heat=1, ceiling="clear")
    assert values["battery_current_ua"] == 584869
    assert values["charge_uah"] == 3916000 * 87 // 100
    assert values["charge_estimated"] is True
    assert values["battery_mode"] == "charging"
    assert values["behaviour"] == "auto"
    assert (values["pd_mode"], values["pd_voltage_uv"], values["pps_offered"]) == ("pps", 8600000, True)
    assert values["heat_level"] == 1
    offline = details(battery, None, Supply(PD, {"online": "0"}), power_bank=False, heat=0, ceiling="clear")
    assert "pd_mode" not in offline
    assert "charger_online" not in offline


async def test_the_details_property_carries_the_panel_values(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    write_tree(sysfs, {"qcom_qg": {"charge_full": "3916000"}})
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {"sysfs": str(sysfs), "backlight": str(tmp_path / "none"), "interval": 3600.0}
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        with anyio.fail_after(5):
            while not await get(client, "Details"):  # noqa: ASYNC110
                # The first sample runs in the plugin's task after the start.
                await anyio.sleep(0.02)
        values = await get(client, "Details")
        assert isinstance(values, dict)
        plain = {key: variant.value for key, variant in values.items()}
        assert plain["battery_voltage_uv"] == 4289410
        assert plain["pd_mode"] == "fixed"
        assert plain["power_bank"] is False
        assert plain["charge_current_ua"] == 1950000
