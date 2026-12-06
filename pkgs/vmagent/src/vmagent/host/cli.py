"""vmagent: talk to the Windows guest's agent, and install it there."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import Final

import anyio
from qemuvm import qmp

from vmagent.protocol import Instance, RemoteError

from . import bench, client, metrics, proxy, qga, screen, unlock

ROOT: Final = "C:\\ProgramData\\vmagent"
ZIP: Final = f"{ROOT}\\bundle.zip"
PYTHONW: Final = f"{ROOT}\\python\\pythonw.exe"
PIN: Final = "~/.config/vmagent/pin"
# 2560x1440 at half size: readable, and small enough to look at.
SCALE: Final = 2
# Run by qga as SYSTEM. Task `vmagent` runs as SYSTEM from boot; task
# `vmagent-user` runs as each user who logs on, elevated: PresentMon and other
# ETW tools need an administrator. Both restart when the agent dies.
INSTALL: Final = f"""
$ErrorActionPreference = 'Stop'
'vmagent','vmagent-user' | ForEach-Object {{ Stop-ScheduledTask -TaskName $_ -ErrorAction SilentlyContinue }}
# Not Get-Process: its Path is empty for the user instance, in another session.
$agents = Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -like '{ROOT}\\*' }}
$agents | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}
$agents | ForEach-Object {{ Wait-Process -Id $_.ProcessId -Timeout 15 -ErrorAction SilentlyContinue }}
Remove-Item -Recurse -Force '{ROOT}\\python','{ROOT}\\lib' -ErrorAction SilentlyContinue
Expand-Archive -Force '{ZIP}' '{ROOT}'
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$system = New-ScheduledTaskAction -Execute '{PYTHONW}' -Argument '-m vmagent.guest --instance system' -WorkingDirectory '{ROOT}'
Register-ScheduledTask -TaskName vmagent -Action $system -Trigger (New-ScheduledTaskTrigger -AtStartup) `
  -Settings $settings -User 'NT AUTHORITY\\SYSTEM' -RunLevel Highest -Force | Out-Null
$user = New-ScheduledTaskAction -Execute '{PYTHONW}' -Argument '-m vmagent.guest --instance user' -WorkingDirectory '{ROOT}'
$users = New-ScheduledTaskPrincipal -GroupId 'BUILTIN\\Users' -RunLevel Highest
Register-ScheduledTask -TaskName vmagent-user -Action $user -Trigger (New-ScheduledTaskTrigger -AtLogOn) `
  -Settings $settings -Principal $users -Force | Out-Null
Start-ScheduledTask -TaskName vmagent
# Runs for whoever is logged on now; nobody at the logon screen is no error.
Start-ScheduledTask -TaskName vmagent-user -ErrorAction SilentlyContinue
'installed'
"""


def _print(value: object) -> None:
    json.dump(value, sys.stdout, indent=1)
    sys.stdout.write("\n")


async def _ping(args: argparse.Namespace) -> int:
    async with client.connect(args.socket) as agent:
        _print(await agent.call("ping"))
    return 0


async def _exec(args: argparse.Namespace) -> int:
    params: dict[str, object] = {
        "argv": args.argv,
        "session": "user" if args.user else "agent",
        "timeout": args.timeout,
    }
    if args.cwd is not None:
        params["cwd"] = args.cwd
    async with client.connect(args.socket) as agent:
        result = await agent.call(
            "exec", params, limit=args.timeout + client.EXEC_MARGIN
        )
    if not isinstance(result, dict):
        _print(result)
        return 1
    sys.stdout.write(str(result.get("stdout", "")))
    sys.stderr.write(str(result.get("stderr", "")))
    code = result.get("exitCode")
    return code if isinstance(code, int) and 0 <= code < 256 else 1


async def _pull(args: argparse.Namespace) -> int:
    async with client.connect(args.socket) as agent:
        size = await agent.pull(args.remote, anyio.Path(args.local))
    _print({"bytes": size})
    return 0


async def _push(args: argparse.Namespace) -> int:
    async with client.connect(args.socket) as agent:
        size = await agent.push(anyio.Path(args.local), args.remote)
    _print({"bytes": size})
    return 0


async def _install(args: argparse.Namespace) -> int:
    bundle = await anyio.Path(args.bundle).read_bytes()
    async with qga.connect(args.qga) as guest:
        made = await guest.run(["cmd.exe", "/c", "mkdir", ROOT])
        if made.code not in (0, 1):  # 1: it exists
            sys.stderr.write(made.stderr.decode("utf-8", "replace"))
            return 1
        await guest.write_file(ZIP, bundle)
        done = await guest.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", INSTALL]
        )
    sys.stdout.write(done.stdout.decode("utf-8", "replace"))
    sys.stderr.write(done.stderr.decode("utf-8", "replace"))
    return done.code


async def _screenshot(args: argparse.Namespace) -> int:
    async with client.connect(client.SOCKETS[Instance.USER]) as agent:
        _print(await screen.screenshot(agent, anyio.Path(args.out), args.scale))
    return 0


async def _click(args: argparse.Namespace) -> int:
    async with client.connect(client.SOCKETS[Instance.USER]) as agent:
        await agent.call(
            "click",
            {"x": args.x, "y": args.y, "scale": args.scale, "right": args.right},
        )
    return 0


async def _key(args: argparse.Namespace) -> int:
    async with client.connect(client.SOCKETS[Instance.USER]) as agent:
        await agent.call("key", {"keys": args.keys})
    return 0


async def _type(args: argparse.Namespace) -> int:
    async with client.connect(client.SOCKETS[Instance.USER]) as agent:
        await agent.call("type", {"text": args.text})
    return 0


async def _unlock(args: argparse.Namespace) -> int:
    path = await anyio.Path(args.pin_file).expanduser()
    pin = (await path.read_text()).strip()
    async with (
        client.connect(client.SOCKETS[Instance.SYSTEM]) as agent,
        qmp.connect(args.qmp) as vm,
    ):
        was = await unlock.unlock(agent, vm, pin)
    _print({"wasLocked": was})
    return 0


async def _proxy(args: argparse.Namespace) -> int:
    await proxy.serve({proxy.socket_for(i): path for i, path in proxy.PORTS.items()})
    return 0


async def _metrics(args: argparse.Namespace) -> int:
    out = anyio.Path(args.out) if args.out else metrics.default_out()
    await metrics.follow(args.metrics_socket, out)
    return 0


async def _bench(args: argparse.Namespace) -> int:
    variants = bench.VARIANTS.validate_json(await anyio.Path(args.variants).read_text())
    path = anyio.Path(args.suite)
    suite = bench.load_suite(await path.read_text(), await path.parent.absolute())
    runs = await bench.matrix(
        variants, suite, anyio.Path(args.out), boots=args.boots, settle=args.settle
    )
    failed = [r for r in runs if r.exit_code != 0]
    _print({"runs": len(runs), "failed": len(failed), "out": args.out})
    return 1 if failed else 0


def main() -> None:
    p = argparse.ArgumentParser(prog="vmagent")
    p.add_argument(
        "--instance",
        type=Instance,
        choices=list(Instance),
        default=Instance.SYSTEM,
        help="system: SYSTEM, from boot; user: the logged-in user, from logon",
    )
    p.add_argument(
        "--socket", help="the agent's port on the host; overrides --instance"
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser(
        "screenshot", help="the user's desktop as a PNG, shrunk by --scale"
    )
    s.add_argument("out")
    s.add_argument("--scale", type=int, default=SCALE)
    c = sub.add_parser(
        "click", help="click at a pixel of a screenshot taken at --scale"
    )
    c.add_argument("x", type=int)
    c.add_argument("y", type=int)
    c.add_argument("--scale", type=int, default=SCALE)
    c.add_argument("--right", action="store_true")
    k = sub.add_parser("key", help="press keys together, e.g. `key alt f4`")
    k.add_argument("keys", nargs="+")
    t = sub.add_parser("type", help="type text as Unicode characters")
    t.add_argument("text")
    u = sub.add_parser(
        "unlock", help="type the PIN at Windows' lock screen, if it is up"
    )
    u.add_argument("--pin-file", default=PIN)
    u.add_argument("--qmp", default=unlock.QMP)
    sub.add_parser("ping", help="the agent's version, host name and uptime, as JSON")
    e = sub.add_parser(
        "exec", help="run a program in the guest; its output and exit code"
    )
    e.add_argument(
        "--user", action="store_true", help="on the logged-in user's desktop"
    )
    e.add_argument(
        "--timeout", type=float, default=300, help="seconds; the guest kills it then"
    )
    e.add_argument("--cwd")
    e.add_argument("argv", nargs="+")
    pl = sub.add_parser("pull", help="copy a guest file here")
    pl.add_argument("remote")
    pl.add_argument("local")
    ps = sub.add_parser("push", help="copy a file into the guest")
    ps.add_argument("local")
    ps.add_argument("remote")
    i = sub.add_parser(
        "install", help="install or update the agent through qemu-guest-agent"
    )
    i.add_argument("--qga", default=qga.SOCKET)
    i.add_argument(
        "--bundle",
        default=os.environ.get("VMAGENT_BUNDLE"),
        required="VMAGENT_BUNDLE" not in os.environ,
    )
    sub.add_parser(
        "proxy",
        help="share the agents' ports among many clients, until killed",
    )
    m = sub.add_parser(
        "metrics",
        help="publish the guest GPU's state for domicile's dashboard, until killed",
    )
    m.add_argument(
        "--out", help="default: $XDG_RUNTIME_DIR/domicile-metrics/vm-rtx3060"
    )
    m.add_argument("--metrics-socket", default=metrics.SOCKET)
    b = sub.add_parser(
        "bench", help="boot each QEMU variant and run a benchmark suite in Windows"
    )
    b.add_argument(
        "--variants", required=True, help="JSON: name -> qemuvm config in the store"
    )
    b.add_argument("--suite", required=True, help="JSON: a list of benchmarks")
    b.add_argument("--out", required=True, help="results directory")
    b.add_argument("--boots", type=int, default=1, help="boots per variant")
    b.add_argument(
        "--settle", type=float, default=bench.SETTLE, help="idle seconds after a boot"
    )
    p.add_argument("-v", "--verbose", action="store_true", help="progress on stderr")
    args = p.parse_args()
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(name)s: %(message)s",
    )
    args.socket = args.socket or client.SOCKETS[args.instance]
    handlers = {
        "bench": _bench,
        "metrics": _metrics,
        "proxy": _proxy,
        "ping": _ping,
        "exec": _exec,
        "pull": _pull,
        "push": _push,
        "install": _install,
        "unlock": _unlock,
        "screenshot": _screenshot,
        "click": _click,
        "key": _key,
        "type": _type,
    }
    # The client's task group wraps these in a group.
    try:
        sys.exit(anyio.run(handlers[args.cmd], args))
    except* (
        RemoteError,
        ConnectionError,
        OSError,
        TimeoutError,
        ValueError,
        qga.QgaError,
        qmp.QmpError,
    ) as group:
        # Two clients (unlock's agent and QMP) nest one group in another.
        for e in leaves(group):
            sys.stderr.write(f"vmagent: {type(e).__name__}: {e}\n")
        sys.exit(1)


def leaves(error: BaseException) -> list[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        return [leaf for e in error.exceptions for leaf in leaves(e)]
    return [error]
