"""The guest GPU's state as files that domicile's hardware dashboard reads.

The layout copies a hwmon chip plus drm's GPU files, in the units those use,
so domicile parses it like the host's own sensors. The directory exists only
while samples arrive: a stopped VM drops out of the charts and leaves no stale
values.
"""

from __future__ import annotations

import contextlib
import logging
import os
from typing import TYPE_CHECKING, Final

import anyio

from vmagent.protocol import RemoteError

from . import client

if TYPE_CHECKING:
    from collections.abc import Mapping

log = logging.getLogger(__name__)

SOCKET: Final = "/run/qemuvm-win11/metrics.sock"
CHIP: Final = "vm-rtx3060"
PERIOD: Final = 1.0
# Neither QEMU nor the guest says when the port's far end appears.
RETRY: Final = 5.0
CALL_LIMIT: Final = 5.0


def default_out() -> anyio.Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return anyio.Path(runtime) / "domicile-metrics" / CHIP


def files(sample: object) -> dict[str, str]:
    """File name -> content for one `gpu` answer from the guest."""
    if not isinstance(sample, dict):
        msg = f"gpu answered {sample!r}"
        raise TypeError(msg)

    def number(key: str) -> int:
        value = sample.get(key)
        if not isinstance(value, int):
            msg = f"sample {key} is {value!r}"
            raise TypeError(msg)
        return value

    return {
        "name": CHIP,
        "temp1_input": str(number("temperature_c") * 1000),
        "temp1_label": "GPU",
        "power1_average": str(number("power_mw") * 1000),
        "power1_label": "GPU",
        "freq1_input": str(number("clock_mhz") * 1_000_000),
        "freq1_label": "GPU",
        "gpu_busy_percent": str(number("busy_percent")),
        "mem_info_vram_used": str(number("vram_used")),
        "mem_info_vram_total": str(number("vram_total")),
    }


async def publish(out: anyio.Path, contents: Mapping[str, str]) -> None:
    """Each file replaced whole: a reader never sees half a value."""
    await out.mkdir(parents=True, exist_ok=True)
    for name, text in contents.items():
        tmp = out / f".{name}.tmp"
        await tmp.write_text(text + "\n")
        await tmp.rename(out / name)


async def withdraw(out: anyio.Path) -> None:
    if not await out.exists():
        return
    async for path in out.iterdir():
        with contextlib.suppress(FileNotFoundError):
            await path.unlink()
    with contextlib.suppress(OSError):
        await out.rmdir()


async def follow(socket: str, out: anyio.Path) -> None:
    """Forever: publish a sample each PERIOD while the guest answers."""
    while True:
        try:
            async with client.connect(socket) as agent:
                while True:
                    sample = await agent.call("gpu", limit=CALL_LIMIT)
                    await publish(out, files(sample))
                    await anyio.sleep(PERIOD)
        except* (
            OSError,
            ConnectionError,
            TimeoutError,
            RemoteError,
            TypeError,
            anyio.BrokenResourceError,
        ) as group:
            log.info("no samples: %s", group.exceptions)
        await withdraw(out)
        await anyio.sleep(RETRY)
