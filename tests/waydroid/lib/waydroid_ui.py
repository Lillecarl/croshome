"""Android's screen in a guest that runs Waydroid, from a phase or ``ctl exec``."""

from __future__ import annotations

import re
import shlex
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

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
    return await _first(phone, f"{wanted}", lambda n: wanted.items() <= n.items())


async def named(phone: Machine, name: str) -> dict[str, str]:
    """The first element on Android's screen with this text or description."""
    return await _first(
        phone, repr(name), lambda n: name in (n.get("text"), n.get("content-desc"))
    )


async def _first(
    phone: Machine, what: str, wanted: Callable[[dict[str, str]], bool]
) -> dict[str, str]:
    async def check() -> dict[str, str] | None:
        return next((n for n in await nodes(phone) if wanted(n)), None)

    return await phone.until(f"an element {what}", check, 60)


async def saw(phone: Machine) -> str:
    """What Android did with the last launch, for a failure's text.

    Its whole log goes to ``/artifacts/logcat.txt``, and what each thread of
    hwcomposer waits for to ``/artifacts/hwcomposer.txt``.
    """
    # Limits: a stuck hwcomposer blocks all that asks SurfaceFlinger.
    done = await phone.execute(
        r"""
        in_android() { timeout 15 waydroid shell -- sh -c "$1" </dev/null; }
        in_android 'logcat -d -v time -b main,system,events,crash' > /artifacts/logcat.txt
        in_android 'debuggerd -b $(pidof android.hardware.graphics.composer@2.1-service)' > /artifacts/hwcomposer.txt
        in_android 'getprop waydroid.active_apps'
        grep -E 'START u0|Displayed' /artifacts/logcat.txt | tail -n 5 | cut -c1-200
        grep -o 'window::create([^:]*' /artifacts/hwcomposer.txt
        """
    )
    return done.stdout


def bounds(node: dict[str, str]) -> tuple[int, int, int, int]:
    left, top, right, bottom = map(int, re.findall(r"\d+", node["bounds"]))
    return left, top, right, bottom
