"""Android's screen in a guest that runs Waydroid, from a phase or ``ctl exec``."""

from __future__ import annotations

import re
import shlex
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vivarium_runner import Machine


async def android(phone: Machine, command: str) -> str:
    # Its own /dev/null: `waydroid shell` reads the caller's stdin.
    done = await phone.succeed(
        f"waydroid shell -- sh -c {shlex.quote(command)} </dev/null"
    )
    return done.stdout.strip()


async def nodes(phone: Machine) -> list[dict[str, str]]:
    # uiautomator reads EXTERNAL_STORAGE, which a shell of init's lacks.
    await android(
        phone, "EXTERNAL_STORAGE=/sdcard uiautomator dump /data/local/tmp/ui.xml"
    )
    xml = await android(phone, "cat /data/local/tmp/ui.xml")
    return [
        dict(re.findall(r'([\w-]+)="([^"]*)"', node))
        for node in re.findall("<node [^>]*>", xml)
    ]


async def find(phone: Machine, **wanted: str) -> dict[str, str]:
    """The first element on Android's screen with these attributes."""

    async def check() -> dict[str, str] | None:
        return next(
            (n for n in await nodes(phone) if wanted.items() <= n.items()), None
        )

    return await phone.until(f"an element {wanted}", check, 60)


def bounds(node: dict[str, str]) -> tuple[int, int, int, int]:
    left, top, right, bottom = map(int, re.findall(r"\d+", node["bounds"]))
    return left, top, right, bottom
