from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import anyio
import pytest
from dbus_fast import Message, MessageType, Variant
from plugd.plugin import bus_name, object_path
from plugd.supervisor import Spec
from plugd.testing import call, daemon
from plugd_power import INTERFACE, Power
from plugd_power.limit import Behaviour, active, decide
from plugd_power.supply import State, Supply, derive, screen_on
from plugd_power.uevent import Uevent, parse

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from anyio.streams.memory import MemoryObjectReceiveStream
    from dbus_fast.aio import MessageBus

POWER = (bus_name("power"), object_path("power"))

# Read from the FP4 on 2026-12-27, on the charger (croshome#27).
FP4 = {
    "qcom_qg": {
        "type": "Battery",
        "status": "Unknown",
        "capacity": "87",
        "voltage_now": "4289410",
        "voltage_ocv": "4301000",
        "current_now": "584869",
        "current_avg": "580000",
        "temp": "291",
    },
    "pm7250b-charger": {
        "type": "USB",
        "status": "Charging",
        "online": "1",
        "voltage_now": "76833024",
        "current_now": "1494485",
    },
    "tcpm-source-psy-c440000.spmi:pmic@2:typec@1500": {
        "type": "USB",
        "online": "1",
        "voltage_now": "5000000",
        "current_now": "2000000",
    },
}

UEVENT = (
    b"change@/devices/platform/soc@0/c440000.spmi/power_supply/pm7250b-charger\0"
    b"ACTION=change\0DEVPATH=/devices/platform/soc@0/c440000.spmi/power_supply/pm7250b-charger\0"
    b"SUBSYSTEM=power_supply\0POWER_SUPPLY_NAME=pm7250b-charger\0POWER_SUPPLY_ONLINE=0\0SEQNUM=4242\0"
)


def write_tree(root: Path, supplies: dict[str, dict[str, str]]) -> None:
    for name, values in supplies.items():
        (root / name).mkdir(parents=True, exist_ok=True)
        for attribute, value in values.items():
            (root / name / attribute).write_text(f"{value}\n")


def test_a_kernel_uevent_parses_and_a_udev_one_does_not() -> None:
    event = parse(UEVENT)
    assert event is not None
    assert event.action == "change"
    assert event.subsystem == "power_supply"
    assert event.properties["POWER_SUPPLY_ONLINE"] == "0"
    assert parse(b"libudev\0\xfe\xed\xca\xfe") is None


def test_the_charger_speaks_when_the_gauge_says_unknown() -> None:
    reading = derive(Supply("qcom_qg", FP4["qcom_qg"]), Supply("pm7250b-charger", FP4["pm7250b-charger"]))
    assert reading.state is State.CHARGING
    assert reading.percentage == 87.0
    assert reading.charger_online
    assert reading.power_w == pytest.approx(4.289410 * 0.584869)


def test_the_battery_status_wins_and_the_current_sign_is_last() -> None:
    charger = Supply("c", {"type": "USB", "status": "Charging", "online": "1"})
    assert derive(Supply("b", {"status": "Full"}), charger).state is State.FULL
    unplugged = Supply("c", {"type": "USB", "status": "Charging", "online": "0"})
    draining = Supply("b", {"status": "Unknown", "current_now": "-300000"})
    assert derive(draining, unplugged).state is State.DISCHARGING
    assert derive(None, None).state is State.UNKNOWN


async def test_the_screen_is_off_when_the_backlight_is_powered_down(tmp_path: Path) -> None:
    lights = tmp_path / "backlight"
    assert await screen_on(anyio.Path(lights))
    (lights / "backlight").mkdir(parents=True)
    (lights / "backlight" / "bl_power").write_text("4\n")
    (lights / "backlight" / "brightness").write_text("1330\n")
    assert not await screen_on(anyio.Path(lights))
    (lights / "backlight" / "bl_power").write_text("0\n")
    assert await screen_on(anyio.Path(lights))


def power_plugin(events: MemoryObjectReceiveStream[Uevent]) -> type[Power]:
    class TestPower(Power):
        async def _uevents_from_test(self) -> AsyncIterator[Uevent]:
            async for event in events:
                yield event

        def _uevents(self) -> AsyncIterator[Uevent]:
            return self._uevents_from_test()

    return TestPower


async def get(client: MessageBus, member: str) -> object:
    [value] = await call(client, *POWER, "org.freedesktop.DBus.Properties", "Get", "ss", [INTERFACE, member])
    assert isinstance(value, Variant)
    return value.value


async def test_a_uevent_updates_the_state_and_both_reach_the_log(bus_address: str, tmp_path: Path) -> None:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {"sysfs": str(sysfs), "backlight": str(tmp_path / "none"), "interval": 3600.0}
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        changes: list[dict[str, object]] = []

        def on_message(msg: Message) -> None:
            # Details changes arrive as signals of their own.
            if msg.message_type is MessageType.SIGNAL and msg.member == "PropertiesChanged" and "State" in msg.body[1]:
                changes.append({k: v.value for k, v in msg.body[1].items()})

        client.add_message_handler(on_message)
        await call(
            client,
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "AddMatch",
            "s",
            [f"type='signal',sender='{POWER[0]}',member='PropertiesChanged'"],
        )
        with anyio.fail_after(5):
            while await get(client, "State") != "charging":  # noqa: ASYNC110
                # The first sample runs in the plugin's task after the start.
                await anyio.sleep(0.02)
        assert await get(client, "Percentage") == 87.0

        write_tree(sysfs, {"pm7250b-charger": {"online": "0", "status": "Discharging"}})
        write_tree(sysfs, {"qcom_qg": {"current_now": "-250000"}})
        event = parse(UEVENT)
        assert event is not None
        await send.send(event)
        with anyio.fail_after(5):
            while not changes or changes[-1]["State"] != "discharging":  # noqa: ASYNC110
                # The signal crosses the bus; nothing in the test can await it.
                await anyio.sleep(0.02)
        assert changes[-1]["ChargerOnline"] is False
        [supplies] = await call(client, *POWER, INTERFACE, "Supplies")
        assert isinstance(supplies, dict)
        assert supplies["qcom_qg"]["capacity"] == "87"

    db = sqlite3.connect(tmp_path / "state" / "plugd.sqlite")
    events = db.execute("SELECT supply, action, properties FROM power_event").fetchall()
    assert [(name, action) for name, action, _ in events] == [("pm7250b-charger", "change")]
    assert '"POWER_SUPPLY_ONLINE": "0"' in events[0][2]
    samples = db.execute("SELECT supply, capacity, current_ua, screen_on FROM power_sample ORDER BY supply").fetchall()
    assert ("qcom_qg", 87, 584869, 1) in samples
    assert len(samples) == len(FP4)


def test_the_limit_inhibits_at_the_limit_and_resumes_below_the_band() -> None:
    assert active("[auto] inhibit-charge force-discharge") is Behaviour.AUTO
    assert active("auto [inhibit-charge] force-discharge") is Behaviour.INHIBIT_CHARGE
    assert active("auto inhibit-charge") is None
    auto, inhibit = Behaviour.AUTO, Behaviour.INHIBIT_CHARGE
    assert decide(80.0, 80.0, 75.0, auto) is inhibit
    assert decide(80.0, 80.0, 75.0, inhibit) is None
    assert decide(78.0, 80.0, 75.0, inhibit) is None
    assert decide(78.0, 80.0, 75.0, auto) is None
    assert decide(75.0, 80.0, 75.0, inhibit) is auto
    assert decide(None, 80.0, 75.0, auto) is None
    assert decide(90.0, 0.0, 75.0, Behaviour.FORCE_DISCHARGE) is None


async def test_the_daemon_rests_the_battery_at_the_limit_and_charges_on_stop(bus_address: str, tmp_path: Path) -> None:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    control = sysfs / "pm7250b-charger" / "charge_behaviour"
    control.write_text("[auto] inhibit-charge force-discharge\n")
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "charge_limit": 80.0,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]):
        with anyio.fail_after(5):
            while control.read_text() != "inhibit-charge":  # noqa: ASYNC110
                # The first sample runs in the plugin's task after the start.
                await anyio.sleep(0.02)
        control.write_text("auto [inhibit-charge] force-discharge\n")
    assert control.read_text() == "auto"


async def test_charging_resumed_by_the_limit_replugs_a_port_with_no_partner(bus_address: str, tmp_path: Path) -> None:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    write_tree(sysfs, {"qcom_qg": {"capacity": "70"}})
    control = sysfs / "pm7250b-charger" / "charge_behaviour"
    typec = tmp_path / "typec"
    (typec / "port0").mkdir(parents=True)
    port_type = typec / "port0" / "port_type"
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "charge_limit": 80.0,
        "typec": str(typec),
        "replug_port": "port0",
        "replug_role": "dual",
        "replug_after": 3600.0,
        "replug_hold": 0.01,
    }
    for partner, after in ((False, "dual"), (True, "[dual] source sink\n")):
        if partner:
            (typec / "port0-partner").mkdir()
        control.write_text("auto [inhibit-charge] force-discharge\n")
        port_type.write_text("[dual] source sink\n")
        async with daemon(bus_address, tmp_path / f"state-{partner}", [Spec("power", power_plugin(receive), settings)]):
            with anyio.fail_after(5):
                while port_type.read_text() != after or control.read_text() != "auto":  # noqa: ASYNC110
                    # The first sample runs in the plugin's task after the start.
                    await anyio.sleep(0.02)
            # A replug holds a source for replug_hold first: past it, nothing more moves.
            await anyio.sleep(0.2)
            assert port_type.read_text() == after


async def test_a_discharge_runs_to_the_floor_then_the_limit_takes_over(bus_address: str, tmp_path: Path) -> None:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    control = sysfs / "pm7250b-charger" / "charge_behaviour"
    control.write_text("auto [inhibit-charge] force-discharge\n")
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {"sysfs": str(sysfs), "backlight": str(tmp_path / "none"), "interval": 3600.0, "charge_limit": 80.0}
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        await call(client, *POWER, INTERFACE, "Discharge", "d", [4.0])
        assert control.read_text() == "force-discharge"
        assert await get(client, "DischargeFloor") == 4.0
        control.write_text("auto inhibit-charge [force-discharge]\n")
        write_tree(sysfs, {"qcom_qg": {"voltage_now": "3990000"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        # Charging returns at the floor; at 87 % the limit then rests the battery.
        assert control.read_text() == "inhibit-charge"
        assert await get(client, "DischargeFloor") == 0.0


async def test_a_discharge_that_ends_in_charging_replugs_a_port_with_no_partner(
    bus_address: str, tmp_path: Path
) -> None:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    write_tree(sysfs, {"qcom_qg": {"capacity": "70"}})
    control = sysfs / "pm7250b-charger" / "charge_behaviour"
    control.write_text("[auto] inhibit-charge force-discharge\n")
    typec = tmp_path / "typec"
    (typec / "port0").mkdir(parents=True)
    port_type = typec / "port0" / "port_type"
    port_type.write_text("[dual] source sink\n")
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "charge_limit": 80.0,
        "typec": str(typec),
        "replug_port": "port0",
        "replug_role": "dual",
        "replug_after": 3600.0,
        "replug_hold": 0.01,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        await call(client, *POWER, INTERFACE, "Discharge", "d", [4.0])
        control.write_text("auto inhibit-charge [force-discharge]\n")
        port_type.write_text("[dual] source sink\n")
        write_tree(sysfs, {"qcom_qg": {"voltage_now": "3990000"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        # At 70 % the limit leaves charging on, so nothing else replugs.
        assert control.read_text() == "auto"
        assert port_type.read_text() == "dual"


async def test_a_charger_that_drops_out_unheld_is_replugged(bus_address: str, tmp_path: Path) -> None:
    typec = tmp_path / "typec"
    (typec / "port0").mkdir(parents=True)
    port_type = typec / "port0" / "port_type"
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    # At 87 % a limit of 80 holds charging off: the bank's drop is expected then.
    for limit, after in ((0.0, "dual"), (80.0, "[dual] source sink\n")):
        sysfs = tmp_path / f"power_supply-{limit}"
        write_tree(sysfs, FP4)
        (sysfs / "pm7250b-charger" / "charge_behaviour").write_text("[auto] inhibit-charge force-discharge\n")
        port_type.write_text("[dual] source sink\n")
        settings = {
            "sysfs": str(sysfs),
            "backlight": str(tmp_path / "none"),
            "interval": 3600.0,
            "charge_limit": limit,
            "typec": str(typec),
            "replug_port": "port0",
            "replug_role": "dual",
            "replug_after": 3600.0,
            "replug_hold": 0.01,
        }
        async with daemon(bus_address, tmp_path / f"state-{limit}", [Spec("power", power_plugin(receive), settings)]) as (
            _sup,
            client,
        ):
            await call(client, *POWER, INTERFACE, "Supplies")
            assert port_type.read_text() == "[dual] source sink\n"
            write_tree(sysfs, {"pm7250b-charger": {"online": "0"}})
            await call(client, *POWER, INTERFACE, "Supplies")
            assert port_type.read_text() == after


async def test_a_ceiling_that_clears_inside_the_limits_band_leaves_charging_off(
    bus_address: str, tmp_path: Path
) -> None:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    control = sysfs / "pm7250b-charger" / "charge_behaviour"
    control.write_text("[auto] inhibit-charge force-discharge\n")
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {
        "sysfs": str(sysfs),
        "backlight": str(tmp_path / "none"),
        "interval": 3600.0,
        "charge_limit": 80.0,
        "ceiling_uv": 4350000,
    }
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        # fp4 2026-12-28: at 80.8 % the limit stopped charging; the voltage still
        # stood high, so the ceiling drained, rested, and cleared at 79.4 %.
        await call(client, *POWER, INTERFACE, "Supplies")
        assert control.read_text() == "inhibit-charge"
        for voltage, capacity, behaviour in (
            ("4364000", "81", "force-discharge"),
            ("4205000", "80", "inhibit-charge"),
            ("4144000", "79", "inhibit-charge"),
        ):
            write_tree(sysfs, {"qcom_qg": {"voltage_now": voltage, "capacity": capacity}})
            await call(client, *POWER, INTERFACE, "Supplies")
            assert control.read_text() == behaviour, voltage


async def test_a_stopped_discharge_charges_again(bus_address: str, tmp_path: Path) -> None:
    sysfs = tmp_path / "power_supply"
    write_tree(sysfs, FP4)
    control = sysfs / "pm7250b-charger" / "charge_behaviour"
    control.write_text("[auto] inhibit-charge force-discharge\n")
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    settings = {"sysfs": str(sysfs), "backlight": str(tmp_path / "none"), "interval": 3600.0}
    async with daemon(bus_address, tmp_path / "state", [Spec("power", power_plugin(receive), settings)]) as (
        _sup,
        client,
    ):
        await call(client, *POWER, INTERFACE, "Discharge", "d", [3.6])
        assert control.read_text() == "force-discharge"
        control.write_text("auto inhibit-charge [force-discharge]\n")
        await call(client, *POWER, INTERFACE, "StopDischarge")
        assert control.read_text() == "auto"
