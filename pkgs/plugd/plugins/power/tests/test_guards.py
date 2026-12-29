from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import anyio
from plugd.supervisor import Spec
from plugd.testing import call, daemon
from plugd_power import INTERFACE
from plugd_power.guard import Ceiling, ceiling_step, heat_level
from plugd_power.pps import Range, Seek, pps_offered, seek_step
from plugd_power.replug import leave_source, reclaim_sink, replug
from plugd_power.uevent import Uevent
from test_power import FP4, POWER, power_plugin, write_tree

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

CHARGER = "pm7250b-charger"
PD = "tcpm-source-psy-c440000.spmi:pmic@2:typec@1500"


def test_the_heat_level_rises_at_a_threshold_and_falls_below_its_band() -> None:
    thresholds = (420, 450)
    assert heat_level(300, thresholds, 20, 0) == 0
    assert heat_level(420, thresholds, 20, 0) == 1
    assert heat_level(455, thresholds, 20, 1) == 2
    assert heat_level(440, thresholds, 20, 2) == 2
    assert heat_level(430, thresholds, 20, 2) == 1
    assert heat_level(410, thresholds, 20, 1) == 1
    assert heat_level(400, thresholds, 20, 2) == 0
    assert heat_level(None, thresholds, 20, 2) == 2


def test_the_ceiling_drains_then_rests_then_clears() -> None:
    ceiling, band = 4_350_000, 100_000
    assert ceiling_step(4_300_000, ceiling, band, Ceiling.CLEAR) is Ceiling.CLEAR
    assert ceiling_step(4_360_000, ceiling, band, Ceiling.CLEAR) is Ceiling.DRAIN
    assert ceiling_step(4_300_000, ceiling, band, Ceiling.DRAIN) is Ceiling.DRAIN
    assert ceiling_step(4_250_000, ceiling, band, Ceiling.DRAIN) is Ceiling.REST
    assert ceiling_step(4_200_000, ceiling, band, Ceiling.REST) is Ceiling.REST
    assert ceiling_step(4_150_000, ceiling, band, Ceiling.REST) is Ceiling.CLEAR
    assert ceiling_step(4_360_000, ceiling, band, Ceiling.REST) is Ceiling.DRAIN
    assert ceiling_step(None, ceiling, band, Ceiling.DRAIN) is Ceiling.DRAIN
    assert ceiling_step(4_500_000, 0, band, Ceiling.DRAIN) is Ceiling.CLEAR


def test_the_pps_seek_steps_down_while_the_current_holds_then_settles_one_up() -> None:
    steps = Range(5_000_000, 9_000_000, 200_000, 0.97)
    seek = seek_step(None, 1_500_000, steps)
    assert seek == Seek(9_000_000, 1_500_000, settled=False)
    seek = seek_step(seek, 1_500_000, steps)
    assert seek.voltage_uv == 8_800_000
    seek = seek_step(seek, 1_520_000, steps)
    assert (seek.voltage_uv, seek.best_ua) == (8_600_000, 1_520_000)
    seek = seek_step(seek, 1_400_000, steps)
    assert seek == Seek(8_800_000, 1_520_000, settled=True)
    assert seek_step(seek, 100_000, steps) == seek


def test_the_pps_seek_stops_at_the_floor() -> None:
    steps = Range(5_000_000, 5_200_000, 200_000, 0.97)
    seek = seek_step(seek_step(None, 1_000_000, steps), 1_000_000, steps)
    assert seek.voltage_uv == 5_000_000
    assert seek_step(seek, 1_000_000, steps) == Seek(5_000_000, 1_000_000, settled=True)


def test_pps_is_offered_when_tcpm_selects_a_pps_type() -> None:
    assert pps_offered("C PD [PD_PPS] PD_SPR_AVS PD_PPS_SPR_AVS\n")
    assert not pps_offered("C [PD] PD_PPS PD_SPR_AVS\n")
    assert not pps_offered("[C] PD PD_PPS\n")


def guarded_tree(tmp_path: Path) -> Path:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    (sysfs / CHARGER / "charge_behaviour").write_text("[auto] inhibit-charge force-discharge\n")
    (sysfs / CHARGER / "constant_charge_current").write_text("1950000\n")
    return sysfs


async def test_the_float_voltage_is_lowered_and_held_after_the_driver_resets_it(
    bus_address: str, tmp_path: Path
) -> None:
    sysfs = guarded_tree(tmp_path)
    float_voltage = sysfs / CHARGER / "constant_charge_voltage"
    float_voltage.write_text("4400000\n")
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "float_voltage_uv": 4_350_000,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        await call(client, *POWER, INTERFACE, "Supplies")
        assert float_voltage.read_text() == "4350000"
        float_voltage.write_text("4400000\n")
        await call(client, *POWER, INTERFACE, "Supplies")
        assert float_voltage.read_text() == "4350000"
    # The lower float voltage outlives plugd: it backs up the charge limit.
    assert float_voltage.read_text() == "4350000"


async def until(check: Callable[[], bool]) -> None:
    with anyio.fail_after(5):
        while not check():  # noqa: ASYNC110
            # The plugin writes sysfs from its own task; nothing signals the test.
            await anyio.sleep(0.02)


async def test_a_hot_battery_or_skin_lowers_the_charge_current_and_cooling_restores_it(
    bus_address: str, tmp_path: Path
) -> None:
    sysfs = guarded_tree(tmp_path)
    thermal = tmp_path / "thermal"
    (thermal / "thermal_zone7").mkdir(parents=True)
    (thermal / "thermal_zone7" / "type").write_text("chg-skin-thermal\n")
    (thermal / "thermal_zone7" / "temp").write_text("34000\n")
    current = sysfs / CHARGER / "constant_charge_current"
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "heat_guard": True,
        "thermal": str(thermal),
        "skin_zone": "chg-skin-thermal",
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        await call(client, *POWER, INTERFACE, "Supplies")
        assert current.read_text().strip() == "1950000"
        write_tree(sysfs, {"qcom_qg": {"temp": "430"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert current.read_text() == "1000000"
        (thermal / "thermal_zone7" / "temp").write_text("51000\n")
        await call(client, *POWER, INTERFACE, "Supplies")
        assert current.read_text() == "500000"
        (thermal / "thermal_zone7" / "temp").write_text("35000\n")
        write_tree(sysfs, {"qcom_qg": {"temp": "300"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert current.read_text() == "1950000"
        write_tree(sysfs, {"qcom_qg": {"temp": "460"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert current.read_text() == "500000"
    # A stopped plugd leaves the full charge current behind.
    assert current.read_text() == "1950000"


async def test_a_cold_battery_charges_slowly_then_not_at_all_and_warmth_restores_both(
    bus_address: str, tmp_path: Path
) -> None:
    sysfs = guarded_tree(tmp_path)
    current = sysfs / CHARGER / "constant_charge_current"
    control = sysfs / CHARGER / "charge_behaviour"
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "heat_guard": True,
        "cold_guard": True,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        await call(client, *POWER, INTERFACE, "Supplies")
        assert current.read_text().strip() == "1950000"
        write_tree(sysfs, {"qcom_qg": {"temp": "100"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert current.read_text() == "780000"
        assert control.read_text().strip() == "[auto] inhibit-charge force-discharge"
        write_tree(sysfs, {"qcom_qg": {"temp": "40"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "inhibit-charge"
        # Inside the band above the cold threshold, charging stays off.
        control.write_text("auto [inhibit-charge] force-discharge\n")
        write_tree(sysfs, {"qcom_qg": {"temp": "60"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text().strip() == "auto [inhibit-charge] force-discharge"
        write_tree(sysfs, {"qcom_qg": {"temp": "80"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "auto"
        assert current.read_text() == "780000"
        control.write_text("[auto] inhibit-charge force-discharge\n")
        write_tree(sysfs, {"qcom_qg": {"temp": "150"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert current.read_text() == "1950000"


async def test_a_battery_past_the_stop_temperature_does_not_charge_until_it_cools(
    bus_address: str, tmp_path: Path
) -> None:
    sysfs = guarded_tree(tmp_path)
    current = sysfs / CHARGER / "constant_charge_current"
    control = sysfs / CHARGER / "charge_behaviour"
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "heat_guard": True,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        write_tree(sysfs, {"qcom_qg": {"temp": "540"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert current.read_text() == "500000"
        assert control.read_text().strip() == "[auto] inhibit-charge force-discharge"
        write_tree(sysfs, {"qcom_qg": {"temp": "560"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "inhibit-charge"
        # Inside the band below the stop threshold, charging stays off.
        control.write_text("auto [inhibit-charge] force-discharge\n")
        write_tree(sysfs, {"qcom_qg": {"temp": "540"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text().strip() == "auto [inhibit-charge] force-discharge"
        write_tree(sysfs, {"qcom_qg": {"temp": "520"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "auto"
        assert current.read_text() == "500000"


async def test_a_battery_over_the_ceiling_drains_rests_and_charges_again(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    control = sysfs / CHARGER / "charge_behaviour"
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "ceiling_uv": 4_350_000,
        "ceiling_hysteresis_uv": 100_000,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text().startswith("[auto]")
        write_tree(sysfs, {"qcom_qg": {"voltage_now": "4360000"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "force-discharge"
        control.write_text("auto inhibit-charge [force-discharge]\n")
        write_tree(sysfs, {"qcom_qg": {"voltage_now": "4240000"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "inhibit-charge"
        control.write_text("auto [inhibit-charge] force-discharge\n")
        write_tree(sysfs, {"qcom_qg": {"voltage_now": "4140000"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "auto"


async def test_charge_current_does_not_trip_the_ceiling_once_the_resistance_is_known(
    bus_address: str, tmp_path: Path
) -> None:
    sysfs = guarded_tree(tmp_path)
    control = sysfs / CHARGER / "charge_behaviour"
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "ceiling_uv": 4_350_000,
        "ceiling_hysteresis_uv": 100_000,
        "battery_resistance_uohm": 220_000,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        # 4.36 V at 1 A in rests at 4.14 V: a cell well under the ceiling.
        write_tree(sysfs, {"qcom_qg": {"voltage_now": "4360000", "current_now": "1000000"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text().startswith("[auto]")
        # The same 4.36 V while draining 0.1 A rests at 4.38 V: over it.
        write_tree(sysfs, {"qcom_qg": {"voltage_now": "4360000", "current_now": "-100000"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "force-discharge"


async def test_a_hot_battery_drains_from_the_lower_ceiling(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    control = sysfs / CHARGER / "charge_behaviour"
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "heat_guard": True,
        "ceiling_uv": 4_350_000,
        "hot_ceiling_uv": 4_100_000,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        write_tree(sysfs, {"qcom_qg": {"voltage_now": "4200000"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text().startswith("[auto]")
        write_tree(sysfs, {"qcom_qg": {"temp": "470"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "force-discharge"


async def test_the_daemon_charges_over_pps_and_steps_the_voltage(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    write_tree(sysfs, {PD: {"usb_type": "C PD [PD_PPS] PD_SPR_AVS", "online": "1"}})
    pd = sysfs / PD
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "pps": True,
        "pps_interval": 0.05,
        "pps_current_ua": 2_000_000,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]):
        await until(lambda: (pd / "voltage_now").read_text() == "8800000")
        assert (pd / "online").read_text() == "2"
        assert (pd / "current_now").read_text() == "2000000"
        write_tree(sysfs, {"qcom_qg": {"current_now": "100000"}})
        await anyio.sleep(0.3)
        settled = (pd / "voltage_now").read_text()
        await anyio.sleep(0.3)
        # Settled: one step back up, then the same voltage on every renewal.
        assert (pd / "voltage_now").read_text() == settled
        assert 5_000_000 <= int(settled) <= 9_000_000
        write_tree(sysfs, {CHARGER: {"charge_behaviour": "auto [inhibit-charge] force-discharge"}})
        await until(lambda: (pd / "online").read_text() == "1")


async def test_a_port_without_a_partner_is_replugged_and_one_with_a_partner_is_not(tmp_path: Path) -> None:
    typec = tmp_path / "typec"
    (typec / "port0").mkdir(parents=True)
    control = typec / "port0" / "port_type"
    control.write_text("[dual] source sink\n")
    seen: list[str] = []

    async def watch() -> None:
        while True:
            seen.append(control.read_text())
            await anyio.sleep(0.01)

    log = logging.getLogger("test")
    async with anyio.create_task_group() as tg:
        tg.start_soon(watch)
        assert await replug(anyio.Path(typec / "port0"), "dual", 0.1, log)
        tg.cancel_scope.cancel()
    seen.append(control.read_text())
    # Source, then sink to attach as the sink, then the normal role.
    # A read can land between write_text's truncate and its write: skip those.
    seen = [text for text in seen if text]
    phases = [text for i, text in enumerate(seen) if i == 0 or seen[i - 1] != text]
    assert phases[1:] == ["source", "sink", "dual"]
    assert control.read_text() == "dual"

    # A port a killed replug left a source ends in its normal role.
    control.write_text("dual [source] sink\n")
    assert await replug(anyio.Path(typec / "port0"), "dual", 0.01, log)
    assert control.read_text() == "dual"

    (typec / "port0-partner").mkdir()
    control.write_text("[dual] source sink\n")
    assert not await replug(anyio.Path(typec / "port0"), "dual", 0.1, log)
    assert control.read_text() == "[dual] source sink\n"

    # Stuck a source with a dual-role bank as its partner: replugged too.
    control.write_text("dual [source] sink\n")
    assert await replug(anyio.Path(typec / "port0"), "dual", 0.01, log)
    assert control.read_text() == "dual"


async def test_a_phone_that_feeds_a_pd_partner_attaches_again_as_the_sink(tmp_path: Path) -> None:
    port = tmp_path / "typec" / "port0"
    partner = tmp_path / "typec" / "port0-partner"
    port.mkdir(parents=True)
    partner.mkdir()
    control = port / "port_type"
    control.write_text("[dual] source sink\n")
    (port / "power_role").write_text("[source] sink\n")
    log = logging.getLogger("test")

    # A USB device with no PD, powered by the phone: left alone.
    (partner / "supports_usb_power_delivery").write_text("no\n")
    assert not await reclaim_sink(anyio.Path(port), "dual", 0.01, log)
    assert control.read_text() == "[dual] source sink\n"

    # A dual-role power bank the phone feeds: through sink, back to dual.
    (partner / "supports_usb_power_delivery").write_text("yes\n")
    assert await reclaim_sink(anyio.Path(port), "dual", 0.01, log)
    assert control.read_text() == "dual"

    # The phone already the sink: nothing to do.
    control.write_text("[dual] source sink\n")
    (port / "power_role").write_text("source [sink]\n")
    assert not await reclaim_sink(anyio.Path(port), "dual", 0.01, log)
    assert control.read_text() == "[dual] source sink\n"

    # No partner: nothing to do.
    (port / "power_role").write_text("[source] sink\n")
    (partner / "supports_usb_power_delivery").unlink()
    partner.rmdir()
    assert not await reclaim_sink(anyio.Path(port), "dual", 0.01, log)


async def test_a_port_still_the_source_under_sink_goes_through_dual(tmp_path: Path) -> None:
    port = tmp_path / "typec" / "port0"
    port.mkdir(parents=True)
    control = port / "port_type"
    control.write_text("dual source [sink]\n")
    (port / "power_role").write_text("[source] sink\n")
    seen: list[str] = []

    async def watch() -> None:
        while True:
            seen.append(control.read_text())
            await anyio.sleep(0.005)

    async with anyio.create_task_group() as tg:
        tg.start_soon(watch)
        await leave_source(anyio.Path(control), "sink", 0.05)
        tg.cancel_scope.cancel()
    seen = [text for text in seen if text]
    phases = [text for i, text in enumerate(seen) if i == 0 or seen[i - 1] != text]
    assert phases[1:] == ["sink", "dual", "sink"]
