from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

import anyio
import pytest
from pyfan import pwm, sensors

if TYPE_CHECKING:
    from pathlib import Path


def _chip(tmp_path: Path) -> anyio.Path:
    d = tmp_path / "hwmon" / "hwmon5"
    d.mkdir(parents=True)
    (d / "name").write_text("nct6798\n")
    for ch, enable, value in [(1, 5, 191), (2, 5, 121), (3, 5, 191)]:
        (d / f"pwm{ch}_enable").write_text(f"{enable}\n")
        (d / f"pwm{ch}").write_text(f"{value}\n")
    return anyio.Path(d)


def _read(chip: anyio.Path, name: str) -> str:
    return pathlib.Path(chip / name).read_text().strip()


@pytest.mark.anyio
async def test_take_write_release_round_trip(tmp_path: Path) -> None:
    chip = _chip(tmp_path)
    state = anyio.Path(tmp_path / "run")
    assert await pwm.find_chip("nct6798", anyio.Path(tmp_path / "hwmon")) == chip
    saved = await pwm.snapshot(chip, [1, 3])
    await pwm.take(chip, saved, state)
    assert _read(chip, "pwm1_enable") == "1"
    assert await pwm.write(chip, 1, 50) == 128
    restored = await pwm.release(chip, [1, 3], state)
    assert [(s.channel, s.enable) for s in restored] == [(1, 5), (3, 5)]
    assert _read(chip, "pwm1_enable") == "5"
    assert not await (state / pwm.SAVED).exists()


@pytest.mark.anyio
async def test_release_without_a_saved_file_hands_back_to_smartfan(
    tmp_path: Path,
) -> None:
    chip = _chip(tmp_path)
    (tmp_path / "hwmon" / "hwmon5" / "pwm2_enable").write_text("1\n")
    await pwm.release(chip, [2], anyio.Path(tmp_path / "run"))
    assert _read(chip, "pwm2_enable") == "5"


@pytest.mark.anyio
async def test_find_chip_refuses_an_absent_chip(tmp_path: Path) -> None:
    _chip(tmp_path)
    with pytest.raises(pwm.ChipError):
        await pwm.find_chip("it8792", anyio.Path(tmp_path / "hwmon"))


def test_energy_counter_rate_and_wrap() -> None:
    assert sensors.energy_watts(None, 10.0, 1.0, 100.0) is None
    assert sensors.energy_watts((10.0, 1.0), 30.0, 3.0, 100.0) == 10.0
    assert sensors.energy_watts((90.0, 1.0), 10.0, 3.0, 100.0) == 10.0


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
