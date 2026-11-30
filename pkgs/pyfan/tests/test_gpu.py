from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from pyfan import gpu

if TYPE_CHECKING:
    from pathlib import Path

PCI = "0000:09:00.0"


def _bind(tmp_path: Path, driver: str | None) -> anyio.Path:
    dev = tmp_path / "devices" / PCI
    dev.mkdir(parents=True)
    if driver is not None:
        target = tmp_path / "drivers" / driver
        target.mkdir(parents=True)
        (dev / "driver").symlink_to(target)
    return anyio.Path(tmp_path / "devices")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("driver", "expected"),
    [("nvidia", True), ("vfio-pci", False), (None, False)],
)
async def test_bound_to_nvidia(
    tmp_path: Path, driver: str | None, expected: bool
) -> None:
    assert await gpu.bound_to_nvidia(PCI, _bind(tmp_path, driver)) is expected


@pytest.mark.anyio
async def test_read_never_opens_nvml_while_vfio_owns_the_card(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def opened(pci: str) -> gpu.Gpu:
        raise AssertionError(f"NVML opened for {pci}")

    monkeypatch.setattr(gpu, "_read_nvml", opened)
    assert await gpu.read(PCI, _bind(tmp_path, "vfio-pci")) is None


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
