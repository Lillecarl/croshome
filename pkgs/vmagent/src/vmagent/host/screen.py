"""The guest desktop from the host: screenshots as PNG, and input."""

from __future__ import annotations

import tempfile
from typing import TYPE_CHECKING

import anyio
import anyio.to_thread
from PIL import Image

if TYPE_CHECKING:
    from vmagent.protocol import Json

    from .client import Client


def to_png(bmp: str, png: str) -> None:
    with Image.open(bmp) as image:
        image.save(png, optimize=True)


async def screenshot(agent: Client, out: anyio.Path, scale: int) -> Json:
    """The desktop shrunk by `scale`, as a PNG at `out`. Coordinates in it
    are what `click` takes with the same scale."""
    shot = await agent.call("screenshot", {"scale": scale})
    if not isinstance(shot, dict):
        msg = f"screenshot answered {shot!r}"
        raise TypeError(msg)
    with tempfile.TemporaryDirectory() as tmp:
        bmp = anyio.Path(tmp) / "screen.bmp"
        await agent.pull(str(shot["path"]), bmp)
        await anyio.to_thread.run_sync(to_png, str(bmp), str(out))
    return {**shot, "path": str(out)}
