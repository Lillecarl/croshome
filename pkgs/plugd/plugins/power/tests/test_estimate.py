from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from plugd_power.estimate import load_profile, parse_profile, percentage, rest_voltage
from plugd_power.supply import Supply, derive

if TYPE_CHECKING:
    from pathlib import Path

SMALL = json.dumps(
    {
        "temps_dc": [0, 250],
        "ocv": [[100, [4300000, 4400000]], [50, [3700000, 3800000]], [0, [3000000, 3000000]]],
    }
)


def test_charging_current_raises_the_terminal_voltage_by_i_times_r() -> None:
    assert rest_voltage(4_300_000, 1_000_000, 220_000) == 4_080_000
    assert rest_voltage(4_000_000, -500_000, 200_000) == 4_100_000
    assert rest_voltage(4_000_000, 1_000_000, 0) == 4_000_000


def test_the_charge_comes_from_the_table_between_rows_and_temperatures() -> None:
    profile = parse_profile(SMALL)
    assert percentage(profile, 3_800_000, 250) == 50.0
    assert percentage(profile, 4_100_000, 250) == pytest.approx(75.0)
    # Halfway between 0 and 25 °C, 50 % sits at 3.75 V.
    assert percentage(profile, 3_750_000, 125) == pytest.approx(50.0)
    assert percentage(profile, 5_000_000, 250) == 100.0
    assert percentage(profile, 2_000_000, 250) == 0.0
    # Outside the table's temperatures, its nearest column holds.
    assert percentage(profile, 3_800_000, 600) == 50.0
    assert percentage(profile, 3_700_000, -100) == 50.0


def test_a_table_out_of_order_or_short_a_column_is_refused() -> None:
    with pytest.raises(ValueError, match="full to empty"):
        parse_profile(json.dumps({"temps_dc": [250], "ocv": [[0, [3000000]], [100, [4400000]]]}))
    with pytest.raises(ValueError, match="one value per temperature"):
        parse_profile(json.dumps({"temps_dc": [0, 250], "ocv": [[100, [4400000]], [0, [3000000]]]}))
    with pytest.raises(ValueError, match="ascending"):
        parse_profile(json.dumps({"temps_dc": [250, 0], "ocv": [[100, [1, 1]], [0, [0, 0]]]}))


async def test_fp4s_profile_ships_by_name_and_reads_the_measured_points(tmp_path: Path) -> None:
    profile = await load_profile("fairphone-fp4")
    (tmp_path / "small.json").write_text(SMALL)
    assert len((await load_profile(str(tmp_path / "small.json"))).rows) == 3
    assert len(profile.rows) == 56
    # 4.097 V at rest, 28 °C: the gauge said 70 %, the cell's table about 75 %.
    assert 73.0 < percentage(profile, 4_097_000, 280) < 76.0
    assert percentage(profile, 4_152_000, 250) == pytest.approx(80.0, abs=0.5)


def test_with_a_profile_the_reading_is_the_estimate_and_without_the_readings_the_gauge() -> None:
    profile = parse_profile(SMALL)
    battery = Supply(
        "qcom_qg",
        {
            "status": "Unknown",
            "capacity": "90",
            "voltage_avg": "4000000",
            "current_avg": "1000000",
            "temp": "250",
        },
    )
    # 4.0 V at 1 A over 0.2 Ω rests at 3.8 V: 50 %, not the gauge's 90 %.
    assert derive(battery, None, profile, 200_000).percentage == 50.0
    assert derive(battery, None).percentage == 90.0
    bare = Supply("qcom_qg", {"status": "Unknown", "capacity": "90", "temp": "250"})
    assert derive(bare, None, profile, 200_000).percentage == 90.0
