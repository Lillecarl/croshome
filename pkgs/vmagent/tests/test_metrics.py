from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from vmagent.guest.server import Agent
from vmagent.host import metrics

if TYPE_CHECKING:
    from pathlib import Path

    from vmagent.protocol import Json

pytestmark = pytest.mark.anyio

SAMPLE: Json = {
    "name": "NVIDIA GeForce RTX 3060",
    "temperature_c": 54,
    "power_mw": 112_345,
    "clock_mhz": 1_852,
    "busy_percent": 97,
    "vram_used": 3_221_225_472,
    "vram_total": 12_884_901_888,
}


def test_files_use_hwmon_and_drm_units() -> None:
    got = metrics.files(SAMPLE)
    assert got["name"] == "vm-rtx3060"
    assert got["temp1_input"] == "54000"
    assert got["power1_average"] == "112345000"
    assert got["freq1_input"] == "1852000000"
    assert got["gpu_busy_percent"] == "97"
    assert got["mem_info_vram_used"] == "3221225472"


def test_files_reject_a_bad_sample() -> None:
    with pytest.raises(TypeError, match="power_mw"):
        metrics.files({**SAMPLE, "power_mw": None})


async def test_follow_publishes_then_withdraws(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(metrics, "PERIOD", 0.01)
    monkeypatch.setattr(metrics, "RETRY", 0.01)
    # The stopped server below leaves the connection open: a silent guest.
    monkeypatch.setattr(metrics, "CALL_LIMIT", 0.2)
    sock = tmp_path / "metrics.sock"
    out = anyio.Path(tmp_path / "domicile-metrics" / "vm-rtx3060")

    async def gpu(params: Json) -> object:
        return SAMPLE

    guest = Agent()
    guest.methods["gpu"] = gpu
    async with anyio.create_task_group() as tg:
        tg.start_soon(metrics.follow, str(sock), out)
        async with (
            await anyio.create_unix_listener(sock) as listener,
            anyio.create_task_group() as serving,
        ):
            serving.start_soon(listener.serve, guest.serve)
            with anyio.fail_after(5):
                while not await (out / "gpu_busy_percent").exists():  # noqa: ASYNC110 — files are the interface
                    await anyio.sleep(0.01)
            assert (await (out / "temp1_input").read_text()) == "54000\n"
            assert not [p async for p in out.glob(".*")]
            serving.cancel_scope.cancel()
        with anyio.fail_after(5):
            while await out.exists():  # noqa: ASYNC110 — files are the interface
                await anyio.sleep(0.01)
        tg.cancel_scope.cancel()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
