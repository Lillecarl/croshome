"""One replug at a time (croshome#49, docs/design/one-replug-at-a-time.md)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import anyio
import pytest
from dbus_fast import DBusError
from plugd.supervisor import Spec
from plugd.testing import call, daemon
from plugd_power import ERROR_REFUSED, INTERFACE, Power
from plugd_power.uevent import Uevent
from test_guards import guarded_tree, until
from test_power import POWER, power_plugin, write_tree

if TYPE_CHECKING:
    from pathlib import Path

    from anyio.streams.memory import MemoryObjectReceiveStream

CHARGER = "pm7250b-charger"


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
        "replug_port": "port0",
        "replug_role": "dual",
        "replug_after": 3600.0,
        "replug_hold": 0.01,
        **extra,
    }


def replugs(caplog: pytest.LogCaptureFixture) -> int:
    return sum("replugging" in record.getMessage() for record in caplog.records)


def online(sysfs: Path, value: str) -> None:
    write_tree(sysfs, {CHARGER: {"online": value}})


def kept(events: MemoryObjectReceiveStream[Uevent], plugins: list[Power]) -> type[Power]:
    base = power_plugin(events)

    class Kept(base):  # type: ignore[valid-type,misc]  # a class made by a factory
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)
            plugins.append(self)

    return Kept


async def test_a_drop_during_the_timer_replug_starts_no_second_replug(
    bus_address: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="plugd.power")
    sysfs = guarded_tree(tmp_path)
    control = port(tmp_path)
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs, replug_after=0.05, replug_hold=0.2))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        await until(lambda: control.read_text() == "source")
        # The replug's own source step takes the charger offline.
        online(sysfs, "0")
        await call(client, *POWER, INTERFACE, "Supplies")
        await until(lambda: control.read_text() == "dual")
        assert replugs(caplog) == 1

        # A real drop later still replugs.
        online(sysfs, "1")
        await call(client, *POWER, INTERFACE, "Supplies")
        control.write_text("[dual] source sink\n")
        online(sysfs, "0")
        await call(client, *POWER, INTERFACE, "Supplies")
        assert replugs(caplog) == 2


async def test_a_limit_release_and_a_drop_in_one_refresh_replug_once(
    bus_address: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="plugd.power")
    sysfs = guarded_tree(tmp_path)
    behaviour = sysfs / CHARGER / "charge_behaviour"
    port(tmp_path)
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    spec = Spec("power", power_plugin(receive), settings(tmp_path, sysfs, charge_limit=80.0))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        # At 87 % the limit holds charging off.
        await until(lambda: behaviour.read_text() == "inhibit-charge")
        behaviour.write_text("auto [inhibit-charge] force-discharge\n")
        write_tree(sysfs, {"qcom_qg": {"capacity": "70"}, CHARGER: {"online": "0"}})
        await call(client, *POWER, INTERFACE, "Supplies")
        assert behaviour.read_text() == "auto"
        assert replugs(caplog) == 1


async def test_d_bus_calls_after_stop_write_nothing(bus_address: str, tmp_path: Path) -> None:
    sysfs = guarded_tree(tmp_path)
    behaviour = sysfs / CHARGER / "charge_behaviour"
    control = port(tmp_path)
    plugins: list[Power] = []
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    extra = {"charge_limit": 80.0, "power_bank_port": "port0", "power_bank_floor": 20.0}
    spec = Spec("power", kept(receive, plugins), settings(tmp_path, sysfs, **extra))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        await until(lambda: behaviour.read_text() == "inhibit-charge")
        [plugin] = plugins
        await plugin.stop()
        assert behaviour.read_text() == "auto"
        behaviour.write_text("[auto] inhibit-charge force-discharge\n")
        online(sysfs, "0")
        await call(client, *POWER, INTERFACE, "Supplies")
        for method, signature, body in (("StartPowerBank", "", []), ("SetPortMode", "s", ["sink"])):
            with pytest.raises(DBusError) as refused:
                await call(client, *POWER, INTERFACE, method, signature, body)
            assert refused.value.type == ERROR_REFUSED
        await call(client, *POWER, INTERFACE, "StopPowerBank")
        assert behaviour.read_text() == "[auto] inhibit-charge force-discharge\n"
        assert control.read_text() == "[dual] source sink\n"


async def test_the_timer_replug_leaves_power_bank_mode_alone(
    bus_address: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="plugd.power")
    sysfs = guarded_tree(tmp_path)
    control = port(tmp_path)
    _send, receive = anyio.create_memory_object_stream[Uevent](4)
    extra = {"replug_after": 1.0, "power_bank_port": "port0", "power_bank_floor": 20.0}
    timer_done = anyio.Event()
    base = power_plugin(receive)

    class Timed(base):  # type: ignore[valid-type,misc]  # a class made by a factory
        async def _replug(self) -> None:
            await super()._replug()
            timer_done.set()

    spec = Spec("power", Timed, settings(tmp_path, sysfs, **extra))
    async with daemon(bus_address, tmp_path / "state", [spec]) as (_sup, client):
        await call(client, *POWER, INTERFACE, "StartPowerBank")
        assert control.read_text() == "source"
        with anyio.fail_after(5):
            await timer_done.wait()
        assert control.read_text() == "source"
        assert replugs(caplog) == 0
