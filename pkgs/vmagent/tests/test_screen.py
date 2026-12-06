from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
import pytest
from PIL import Image
from vmagent.host import screen

if TYPE_CHECKING:
    from pathlib import Path

    from vmagent.protocol import Json

pytestmark = pytest.mark.anyio


class Guest:
    """A user agent whose screen is a 3x2 bitmap in a BMP file."""

    def __init__(self, bmp: Path) -> None:
        self.bmp = bmp
        self.calls: list[tuple[str, Json | None]] = []

    async def call(self, method: str, params: Json | None = None) -> object:
        self.calls.append((method, params))
        return {"path": "C:\\screen.bmp", "width": 3, "height": 2, "scale": 2}

    async def pull(self, remote: str, local: anyio.Path) -> int:
        data = self.bmp.read_bytes()
        await local.write_bytes(data)
        return len(data)


async def test_screenshot_becomes_a_png(tmp_path: Path) -> None:
    bmp = tmp_path / "in.bmp"
    Image.new("RGB", (3, 2), (10, 200, 30)).save(bmp)
    guest = Guest(bmp)
    out = tmp_path / "shot.png"
    meta = await screen.screenshot(guest, anyio.Path(out), 2)  # type: ignore[arg-type]
    assert guest.calls == [("screenshot", {"scale": 2})]
    assert meta["path"] == str(out)
    with Image.open(out) as png:
        assert png.format == "PNG"
        assert png.size == (3, 2)
        assert png.getpixel((1, 1)) == (10, 200, 30)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
