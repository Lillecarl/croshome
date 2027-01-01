"""The desks on the FP4: the user's session and the greeter, through the domicile CLI."""

from __future__ import annotations

import json
import shlex
import sys
from enum import StrEnum
from typing import TYPE_CHECKING, Final

import anyio

if TYPE_CHECKING:
    from .link import Phone


class Desk(StrEnum):
    """The user each desk runs as, with its runtime directory."""

    USER = "lillecarl"
    GREETER = "greeter"


RUNTIME: Final = {Desk.USER: "/run/user/1000", Desk.GREETER: "/run/user/991"}
DOMICILE: Final = "/run/current-system/sw/bin/domicile"
SCREENSHOT: Final = "/tmp/s.png"


def as_desk(desk: Desk, command: str) -> str:
    """``command`` as the desk's user, with the desk's newest domicile socket."""
    runtime = RUNTIME[desk]
    inner = (
        f"export XDG_RUNTIME_DIR={runtime} "
        f"DOMICILE_SOCK=$(ls -t {runtime}/domicile-ipc.*.sock 2>/dev/null | head -1); {command}"
    )
    return f"su {desk} -s /bin/sh -c {shlex.quote(inner)}"


def domicile(args: str, desk: Desk = Desk.USER) -> str:
    return as_desk(desk, f"{DOMICILE} {args}")


async def status(phone: Phone, desk: Desk) -> dict[str, bool] | None:
    """The desk's lock and screen state, or ``None`` when no desk answers there."""
    result = await phone.run(domicile("status --json", desk), check=False)
    # adb reports success with empty output when su's command fails.
    if result.returncode != 0 or not result.text.lstrip().startswith("{"):
        return None
    full = json.loads(result.stdout)["status"]
    return {"locked": full["locked"], "screens_off": full["screens_off"]}


async def wake(phone: Phone, desk: Desk = Desk.USER) -> None:
    """Light blanked screens: the desk swallows the touch that wakes them (Lillecarl/domicile#66)."""
    await phone.run(domicile("wake-displays", desk), check=False)


async def screenshot(phone: Phone, name: str) -> bool:
    """The screen into ``name``.png; False, with the reason on stderr, when none was taken."""
    # The compositor never answers a screenshot while the screens are dark.
    await wake(phone)
    # domicile refuses a screenshot while locked; a leftover file would pass for a fresh one.
    said = await phone.text(
        f"rm -f {SCREENSHOT}; {domicile(f'screenshot {SCREENSHOT}')} 2>&1", check=False
    )
    if (
        await phone.text(f"test -s {SCREENSHOT} && echo ok", check=False)
    ).strip() != "ok":
        sys.stderr.write(f"fp4: no screenshot: {said.strip()}\n")
        return False
    await anyio.Path(f"{name}.png").write_bytes(await phone.pull(SCREENSHOT))
    return True


async def evaluate(phone: Phone, expression: str, window: str = "shell") -> object:
    """``expression``'s value in a page of the user's desk, promises awaited."""
    params = json.dumps(
        {"expression": expression, "returnByValue": True, "awaitPromise": True}
    )
    out = await phone.text(
        domicile(
            f"call-devtools --window {shlex.quote(window)} Runtime.evaluate {shlex.quote(params)}"
        )
    )
    answer = json.loads(out)
    if "exceptionDetails" in answer:
        raise RuntimeError(
            f"the page threw: {answer['exceptionDetails'].get('text', answer['exceptionDetails'])}"
        )
    return answer["result"].get("value")
