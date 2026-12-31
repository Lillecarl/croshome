"""fp4: drive the FP4 the way a person does, and deploy or reboot it.

Coordinates are CSS px of the 432x936 desk. stdout holds the result (JSON,
or the screenshot's path); progress and refusals go to stderr.

Commands that change the phone's state step aside while a person uses it
(:mod:`fp4tools.guard`): exit 3, unless ``--force`` comes before the command.
Input also stops when the skin is too hot (exit 2).
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from enum import StrEnum
from typing import Final

import anyio

from .call import CALLER_ID, FP4_NUMBER, call_test
from .charge import FLOOR, cycle
from .desk import domicile, evaluate, screenshot, wake
from .guard import IN_USE_EXIT, InUse, step_aside
from .link import Phone, PhoneError
from .system import deploy, reboot
from .touch import HOT, KEYS, chord, key, press, presses, skin, swipe
from .unlock import DEFAULT_PIN, unlock

HOT_EXIT: Final = 2
SETTLE_SECONDS: Final = 1.0


class Command(StrEnum):
    SHOT = "shot"
    TAP = "tap"
    PRESS = "press"
    SWIPE = "swipe"
    KEY = "key"
    CHORD = "chord"
    UNLOCK = "unlock"
    EVAL = "eval"
    DOMICILE = "domicile"
    DEPLOY = "deploy"
    REBOOT = "reboot"
    CHARGE_CYCLE = "charge-cycle"
    CALL_TEST = "call-test"


#: Commands that put input in.
INPUT: Final = frozenset(
    {
        Command.TAP,
        Command.PRESS,
        Command.SWIPE,
        Command.KEY,
        Command.CHORD,
        Command.UNLOCK,
    }
)
#: Commands that change the phone's state, and so step aside while a person uses it.
GUARDED: Final = INPUT | {
    Command.DEPLOY,
    Command.REBOOT,
    Command.CHARGE_CYCLE,
    Command.CALL_TEST,
}


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="fp4", description=__doc__.splitlines()[0] if __doc__ else None
    )
    parser.add_argument(
        "--force", action="store_true", help="act even while a person uses the phone"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser(Command.SHOT, help="screenshot to NAME.png")
    p.add_argument("name")
    p = sub.add_parser(Command.TAP, help="tap, then screenshot to NAME.png if given")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p.add_argument("name", nargs="?")
    p.add_argument(
        "--times",
        type=int,
        default=1,
        help="taps in one command, as a double tap or a tap that confirms the one before",
    )
    p.add_argument("--gap", type=float, default=0.3, help="seconds between the taps")
    p = sub.add_parser(Command.PRESS, help="long press")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p.add_argument("seconds", type=float)
    p.add_argument("name", nargs="?")
    p = sub.add_parser(Command.SWIPE)
    for coord in ("x1", "y1", "x2", "y2"):
        p.add_argument(coord, type=float)
    p.add_argument("name", nargs="?")
    p.add_argument("--steps", type=int, default=12)
    p.add_argument("--hold", type=float, default=0.03)
    p = sub.add_parser(Command.KEY, help="press a hardware key")
    p.add_argument("key", choices=KEYS)
    p.add_argument("name", nargs="?")
    p.add_argument("--hold", type=float, default=0.1)
    p.add_argument("--times", type=int, default=1)
    p.add_argument("--gap", type=float, default=0.1)
    p = sub.add_parser(Command.CHORD, help="two hardware keys held together")
    p.add_argument("first", choices=KEYS)
    p.add_argument("second", choices=KEYS)
    p.add_argument("name", nargs="?")
    p.add_argument("--gap", type=float, default=0.05)
    p.add_argument("--hold", type=float, default=0.2)
    p = sub.add_parser(
        Command.UNLOCK, help="log in at the greeter or unlock the lock screen"
    )
    p.add_argument("pin", nargs="?", default=DEFAULT_PIN)
    p = sub.add_parser(
        Command.EVAL, help="a JavaScript expression's value in a page, as JSON"
    )
    p.add_argument("expression")
    p.add_argument("--window", default="shell")
    p = sub.add_parser(Command.DOMICILE, help="the domicile CLI as the desk user")
    p.add_argument("args", nargs=argparse.REMAINDER)
    p = sub.add_parser(
        Command.DEPLOY, help="switch to SYSTEM, start a fresh session, log in"
    )
    p.add_argument("system")
    p.add_argument("--pin", default=DEFAULT_PIN)
    p = sub.add_parser(
        Command.REBOOT, help="reboot, into SYSTEM if given, and wait for the boot"
    )
    p.add_argument("--set", dest="system", metavar="SYSTEM")
    p.add_argument("--timeout", type=float, default=600.0)
    p = sub.add_parser(
        Command.CHARGE_CYCLE,
        help="discharge to a floor and charge again, for a battery test",
    )
    p.add_argument(
        "--floor", type=float, default=FLOOR, help="rest voltage to discharge to (V)"
    )
    p.add_argument("--until", choices=("charging", "held"), default="charging")
    p.add_argument("--timeout", type=float, default=3 * 3600.0)
    p.add_argument("--pin", default=DEFAULT_PIN)
    p = sub.add_parser(
        Command.CALL_TEST,
        help="Twilio calls the phone; answer, Speaker and hang up by touch, and check the sound",
    )
    p.add_argument("--to", default=FP4_NUMBER)
    p.add_argument(
        "--caller", default=CALLER_ID, help="a caller ID verified on the Twilio account"
    )
    p.add_argument(
        "--record",
        action="store_true",
        help="record the call through imsd and check the file",
    )
    return parser.parse_args(argv)


def emit(result: object) -> None:
    print(json.dumps(result))


async def after(phone: Phone, name: str | None) -> None:
    """A screenshot once the input has settled, when ``name`` asks for one."""
    if name:
        await anyio.sleep(SETTLE_SECONDS)
        if await screenshot(phone, name):
            print(f"{name}.png")


async def refused(phone: Phone, cmd: Command, force: bool) -> int | None:
    """The exit code when ``cmd`` must not run now, or ``None``."""
    if cmd in INPUT and (hot := await skin(phone)) > HOT:
        sys.stderr.write(f"fp4: skin at {hot:.1f} °C, over {HOT}: let it cool\n")
        return HOT_EXIT
    if cmd in GUARDED and not force:
        try:
            await step_aside(phone)
        except InUse as used:
            sys.stderr.write(f"fp4: {used}\n")
            return IN_USE_EXIT
    return None


async def run(phone: Phone, cmd: Command, args: argparse.Namespace) -> int:
    """Every command but reboot, over one held connection."""
    if cmd in {Command.TAP, Command.PRESS, Command.SWIPE}:
        await wake(phone)
    match cmd:
        case Command.SHOT:
            if not await screenshot(phone, args.name):
                return 1
            print(f"{args.name}.png")
        case Command.TAP:
            await presses(phone, [(args.x, args.y)] * args.times, args.gap)
            await after(phone, args.name)
        case Command.PRESS:
            await press(phone, args.x, args.y, args.seconds)
            await after(phone, args.name)
        case Command.SWIPE:
            await swipe(
                phone, (args.x1, args.y1), (args.x2, args.y2), args.steps, args.hold
            )
            await after(phone, args.name)
        case Command.KEY:
            await key(phone, args.key, args.hold, args.times, args.gap)
            await after(phone, args.name)
        case Command.CHORD:
            await chord(phone, args.first, args.second, args.gap, args.hold)
            await after(phone, args.name)
        case Command.UNLOCK:
            result = await unlock(phone, args.pin)
            emit(result)
            return 0 if result["locked"] is False else 1
        case Command.EVAL:
            emit(await evaluate(phone, args.expression, args.window))
        case Command.DOMICILE:
            sys.stdout.write(await phone.text(domicile(shlex.join(args.args))))
        case Command.DEPLOY:
            result = await deploy(phone, args.system, args.pin)
            emit(result)
            return 0 if result.get("locked") is False else 1
        case Command.CHARGE_CYCLE:
            code, readings = await cycle(
                phone,
                floor=args.floor,
                until=args.until,
                within=args.timeout,
                pin=args.pin,
            )
            emit(readings)
            return code
        case Command.CALL_TEST:
            result = await call_test(phone, args.to, args.caller, args.record)
            emit(result)
            return 0 if result["passed"] else 1
    return 0


async def amain(args: argparse.Namespace) -> int:
    cmd = Command(args.cmd)
    async with Phone() as phone:
        if (code := await refused(phone, cmd, args.force)) is not None:
            return code
        if cmd != Command.REBOOT:
            return await run(phone, cmd, args)
    # The connection drops with the boot: reboot opens its own each time it asks.
    code, result = await reboot(args.system, args.timeout)
    emit(result)
    return code


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    try:
        return anyio.run(amain, args)
    except KeyboardInterrupt:
        # A charge cycle has already put the phone back by the time this propagates.
        return 130
    except PhoneError as error:
        sys.stderr.write(f"fp4: {error}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
