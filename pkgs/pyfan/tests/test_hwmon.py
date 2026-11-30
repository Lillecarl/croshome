from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from pyfan import hwmon

if TYPE_CHECKING:
    from pathlib import Path


def _chip(root: Path, name: str, files: dict[str, str]) -> None:
    d = root / name
    d.mkdir()
    for k, v in files.items():
        (d / k).write_text(v + "\n")


@pytest.mark.anyio
async def test_reads_nct6798_shape(tmp_path: Path) -> None:
    _chip(
        tmp_path,
        "hwmon5",
        {
            "name": "nct6798",
            "temp1_input": "38000",
            "temp1_label": "SYSTIN",
            "temp13_input": "67125",
            "temp13_label": "TSI0_TEMP",
            "fan2_input": "1272",
            "pwm2": "152",
            "pwm2_enable": "5",
            "pwm2_mode": "1",
        },
    )
    (chip,) = await hwmon.read_all(anyio.Path(tmp_path))
    assert chip.name == "nct6798"
    assert [(t.channel, t.label, t.celsius) for t in chip.temps] == [
        (1, "SYSTIN", 38.0),
        (13, "TSI0_TEMP", 67.125),
    ]
    assert [(f.channel, f.label, f.rpm) for f in chip.fans] == [(2, "fan2", 1272)]
    assert chip.pwms == [hwmon.Pwm(2, 152, 5, 1)]


@pytest.mark.anyio
async def test_power_energy_and_unreadable(tmp_path: Path) -> None:
    _chip(
        tmp_path,
        "hwmon0",
        {"name": "i915", "energy1_input": "2500000", "power1_input": "12000000"},
    )
    (tmp_path / "hwmon0" / "temp1_input").mkdir()  # read fails: skipped, not raised
    (chip,) = await hwmon.read_all(anyio.Path(tmp_path))
    assert chip.energy_joules == {1: 2.5}
    assert chip.power_watts == {1: 12.0}
    assert chip.temps == []


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
