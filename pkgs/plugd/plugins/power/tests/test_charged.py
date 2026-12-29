"""Charge throughput (croshome#35)."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import anyio
import pytest
from plugd_power.charged import NS_PER_HOUR, Charged, count, row, stored
from test_power import get
from test_restart import spec, tree

from plugd import Stamp
from plugd.testing import daemon

if TYPE_CHECKING:
    from pathlib import Path

    from dbus_fast.aio import MessageBus

MINUTE = 60 * 10**9
GAP = 10 * MINUTE


def at(minutes: float, boot: str = "a") -> Stamp:
    return Stamp(boot, round(minutes * MINUTE), 1_000 * 10**9 + round(minutes * MINUTE))


def test_the_first_sample_starts_the_count_at_zero() -> None:
    charged = count(None, at(0), 1_000_000, GAP)
    assert charged == Charged(0.0, 1_000 * 10**9, "a", 0, 1_000_000)


def test_charging_adds_the_trapezoid_and_discharging_adds_nothing() -> None:
    charged = count(count(None, at(0), 1_000_000, GAP), at(6), 2_000_000, GAP)
    assert charged.charged_uah == pytest.approx(1_500_000 * 0.1)
    # From charging into discharging: only the positive half counts.
    charged = count(charged, at(12), -2_000_000, GAP)
    assert charged.charged_uah == pytest.approx(150_000 + 1_000_000 * 0.1)
    charged = count(charged, at(18), -500_000, GAP)
    assert charged.charged_uah == pytest.approx(250_000)
    assert charged.since_wall_ns == 1_000 * 10**9


def test_a_gap_a_new_boot_or_an_unknown_current_adds_nothing() -> None:
    charged = count(None, at(0), 1_000_000, GAP)
    assert count(charged, at(11), 1_000_000, GAP).charged_uah == 0.0
    assert count(charged, at(1, boot="b"), 1_000_000, GAP).charged_uah == 0.0
    unknown = count(charged, at(1), None, GAP)
    assert unknown.charged_uah == 0.0
    assert count(unknown, at(2), 1_000_000, GAP).charged_uah == 0.0
    # The count goes on from the later sample.
    after_gap = count(charged, at(11), 1_000_000, GAP)
    assert count(after_gap, at(11 + 60), 1_000_000, 2 * NS_PER_HOUR).charged_uah == pytest.approx(1_000_000)


def test_the_stored_row_round_trips_and_a_bad_one_is_ignored() -> None:
    charged = Charged(12.5, 7, "a", 9, None)
    assert stored([row(charged)]) == charged
    assert stored([]) is None
    assert stored([("x", 7, "a", 9, None)]) is None


async def details_once(client: MessageBus, key: str) -> dict[str, object]:
    """Details once *key* is in them and not zero."""
    details: dict[str, object] = {}
    with anyio.fail_after(5):
        while not details.get(key):
            # Samples come from the plugin's own timer; nothing signals the test.
            await anyio.sleep(0.05)
            value = await get(client, "Details")
            assert isinstance(value, dict)
            details = {name: variant.value for name, variant in value.items()}
    return details


async def test_the_count_reaches_details_and_survives_a_restart(bus_address: str, tmp_path: Path) -> None:
    sysfs, _control = tree(tmp_path, "[auto] inhibit-charge force-discharge\n")
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs, interval=0.05)]) as (_sup, client):
        details = await details_once(client, "charged_uah")
        since = details["charged_since_s"]
        assert isinstance(since, int)
    db = sqlite3.connect(tmp_path / "state" / "plugd.sqlite")
    [(before,)] = db.execute("SELECT charged_uah FROM power_charged").fetchall()
    db.close()
    assert before > 0
    async with daemon(bus_address, tmp_path / "state", [spec(tmp_path, sysfs, interval=0.05)]) as (_sup, client):
        details = await details_once(client, "charged_since_s")
        assert details["charged_since_s"] == since
        charged = details["charged_uah"]
        assert isinstance(charged, int)
        assert charged >= int(before)
