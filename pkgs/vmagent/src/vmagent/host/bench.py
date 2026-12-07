"""Benchmark QEMU variants: boot each one, run a suite in Windows, keep everything.

A variant is a qemuvm config in the store (`qemuvm variant set`). A run
writes, under its output directory:

    <variant>/boot-<n>/meta.json            the config, QEMU's argv, the guest's driver and build
    <variant>/boot-<n>/<benchmark>.json     exit code, time, stdout, stderr
    <variant>/boot-<n>/<benchmark>/...      files the benchmark left in the guest
    results.jsonl                           one line per benchmark run
"""

from __future__ import annotations

import contextlib
import datetime
import json
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Final, Protocol

import anyio
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from qemuvm import qmp

from vmagent.protocol import Instance, RemoteError

from . import client, proxy, unlock

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Sequence
    from contextlib import AbstractAsyncContextManager

    from .client import Client

    type Connect = Callable[[Instance], AbstractAsyncContextManager[Client]]

log = logging.getLogger(__name__)

UNIT: Final = "qemuvm-win11.service"
VM: Final = "win11"
# Neither the boot nor the agent's start announce themselves; a ping that
# answers is the only sign.
PING_TRY: Final = 5.0
PING_GAP: Final = 2.0
BOOT_LIMIT: Final = 300.0
SETTLE: Final = 60.0
GUEST_DIR: Final = "C:\\ProgramData\\vmagent\\bench"
PIN: Final = "~/.config/vmagent/pin"
# What the proxy answers while the guest boots.
NOT_UP: Final = frozenset({proxy.UNAVAILABLE, proxy.DISCONNECTED})


class Benchmark(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    argv: list[str]
    timeout: float = 1800
    # Guest files to copy back after the run. `{dir}` in argv and here is a
    # fresh guest directory for this run.
    pull: list[str] = Field(default_factory=list)
    # Host files copied into `{dir}` before the run, by their own name.
    # Relative to the suite file.
    push: list[str] = Field(default_factory=list)
    instance: Instance = Instance.USER
    # Runs after argv however it ended, on the same agent. A killed run
    # once left cs2.exe at full GPU load (2026-12-07).
    cleanup: list[str] = Field(default_factory=list)


CLEANUP_LIMIT: Final = 60.0

SUITE: Final = TypeAdapter(list[Benchmark])


def load_suite(text: str, base: anyio.Path) -> list[Benchmark]:
    """The suite in `text`, its `push` paths made absolute against `base`."""
    return [
        b.model_copy(update={"push": [str(base / p) for p in b.push]})
        for b in SUITE.validate_json(text)
    ]


VARIANTS: Final = TypeAdapter(dict[str, str])


class Host(Protocol):
    async def stop(self) -> None: ...
    async def use(self, config: str | None) -> None: ...
    async def start(self) -> None: ...
    async def unlock(self) -> None: ...
    async def stats(self) -> dict[str, int]: ...


def kvm_counters(vm: object, vcpus: object) -> dict[str, int]:
    """KVM's counters from QMP query-stats: VM-wide ones as they are, per-vCPU ones summed.

    With AVIC active, interrupts skip KVM's injection path, so
    irq_injections and exits show whether it works.
    """
    out: dict[str, int] = {}
    for provider in [*_providers(vm), *_providers(vcpus)]:
        for stat in provider.get("stats", []):
            name, value = stat.get("name"), stat.get("value")
            if isinstance(name, str) and type(value) is int:
                out[name] = out.get(name, 0) + value
    return out


def _providers(answer: object) -> list[dict[str, list[dict[str, object]]]]:
    # query-stats answers [{"provider": "kvm", "stats": [{"name", "value"}]}],
    # one entry per vCPU for target=vcpu; histograms carry list values.
    return answer if isinstance(answer, list) else []  # type: ignore[return-value]


def delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {k: v - before.get(k, 0) for k, v in after.items()}


@dataclass(frozen=True, slots=True)
class Systemd:
    """The real host: systemctl through polkit, `qemuvm variant` through sudo."""

    unit: str = UNIT
    vm: str = VM

    async def stop(self) -> None:
        await anyio.run_process(["systemctl", "stop", self.unit])

    async def use(self, config: str | None) -> None:
        tail = ["set", config] if config else ["clear", self.vm]
        await anyio.run_process(
            [
                "sudo",
                "--non-interactive",
                "/run/current-system/sw/bin/qemuvm",
                "variant",
                *tail,
            ]
        )

    async def start(self) -> None:
        await anyio.run_process(["systemctl", "start", self.unit])

    async def unlock(self) -> None:
        path = await anyio.Path(PIN).expanduser()
        pin = (await path.read_text()).strip()
        async with (
            client.connect(client.SOCKETS[Instance.SYSTEM]) as agent,
            qmp.connect(unlock.QMP) as vm,
        ):
            await unlock.unlock(agent, vm, pin)

    async def stats(self) -> dict[str, int]:
        async with qmp.connect(unlock.QMP) as vm:
            return kvm_counters(
                await vm.execute("query-stats", {"target": "vm"}),
                await vm.execute("query-stats", {"target": "vcpu"}),
            )


@dataclass(frozen=True, slots=True)
class Run:
    variant: str
    boot: int
    benchmark: str
    exit_code: int | None
    seconds: float
    error: str | None = None
    pulled: list[str] = field(default_factory=list)


@contextlib.asynccontextmanager
async def _connect(instance: Instance) -> AsyncIterator[Client]:
    async with client.connect(client.SOCKETS[instance]) as agent:
        yield agent


def leaves(group: BaseExceptionGroup[RemoteError]) -> list[RemoteError]:
    return [
        e
        for sub in group.exceptions
        for e in (leaves(sub) if isinstance(sub, BaseExceptionGroup) else [sub])
    ]


async def until_up(connect: Connect, instance: Instance, limit: float) -> object:
    """The agent's ping, once it answers."""
    with anyio.fail_after(limit):
        while True:
            # except*: client.connect's task group wraps what the call raises.
            try:
                async with connect(instance) as agent:
                    with anyio.move_on_after(PING_TRY):
                        return await agent.call("ping")
            except* OSError, ConnectionError:
                pass
            except* RemoteError as group:
                if any(e.kind not in NOT_UP for e in leaves(group)):
                    raise
            await anyio.sleep(PING_GAP)


async def _exec(agent: Client, argv: Sequence[str], limit: float) -> dict[str, object]:
    # The guest enforces it: it kills the program, then answers.
    answer = await agent.call(
        "exec",
        {"argv": list(argv), "timeout": limit},
        limit=limit + client.EXEC_MARGIN,
    )
    if not isinstance(answer, dict):
        msg = f"exec answered {answer!r}"
        raise TypeError(msg)
    return answer


async def guest_facts(connect: Connect) -> dict[str, object]:
    async with connect(Instance.SYSTEM) as agent:
        gpu = await _exec(
            agent,
            ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
            30,
        )
        build = await _exec(agent, ["cmd.exe", "/c", "ver"], 30)
    return {
        "gpu": str(gpu.get("stdout", "")).strip(),
        "windows": str(build.get("stdout", "")).strip(),
    }


def expand(text: str, guest_dir: str) -> str:
    return text.replace("{dir}", guest_dir)


async def _cleanup(agent: Client, bench: Benchmark, guest_dir: str) -> None:
    if not bench.cleanup:
        return
    with anyio.CancelScope(shield=True):
        try:
            await _exec(
                agent, [expand(a, guest_dir) for a in bench.cleanup], CLEANUP_LIMIT
            )
        except Exception:
            log.exception("%s: cleanup failed", bench.name)


async def run_benchmark(
    connect: Connect,
    bench: Benchmark,
    *,
    variant: str,
    boot: int,
    out: anyio.Path,
    tag: str,
) -> Run:
    guest_dir = f"{GUEST_DIR}\\{tag}\\{bench.name}"
    argv = [expand(a, guest_dir) for a in bench.argv]
    began = time.monotonic()
    async with connect(bench.instance) as agent:
        await _exec(agent, ["cmd.exe", "/c", "mkdir", guest_dir], 30)
        for local in bench.push:
            path = anyio.Path(local)
            await agent.push(path, f"{guest_dir}\\{path.name}")
        try:
            answer = await _exec(agent, argv, bench.timeout)
        except Exception as e:
            return Run(
                variant, boot, bench.name, None, time.monotonic() - began, str(e)
            )
        finally:
            await _cleanup(agent, bench, guest_dir)
        seconds = time.monotonic() - began
        await (out / f"{bench.name}.json").write_text(json.dumps(answer, indent=1))
        pulled = []
        for remote in (expand(p, guest_dir) for p in bench.pull):
            local = out / bench.name / PureWindowsPath(remote).name
            await local.parent.mkdir(parents=True, exist_ok=True)
            await agent.pull(remote, local)
            pulled.append(str(local))
    code = answer.get("exitCode")
    return Run(
        variant,
        boot,
        bench.name,
        code if isinstance(code, int) else None,
        seconds,
        pulled=pulled,
    )


async def boot(host: Host, config: str | None, connect: Connect) -> None:
    await host.stop()
    await host.use(config)
    await host.start()
    await until_up(connect, Instance.SYSTEM, BOOT_LIMIT)
    await host.unlock()
    await until_up(connect, Instance.USER, BOOT_LIMIT)


async def matrix(
    variants: dict[str, str],
    suite: Sequence[Benchmark],
    out: anyio.Path,
    *,
    boots: int = 1,
    settle: float = SETTLE,
    host: Host | None = None,
    connect: Connect = _connect,
) -> list[Run]:
    """Each variant `boots` times, the suite once per boot. The VM ends stopped, on its own config.

    Boots interleave (A B A B, not A A B B), so a drift on the host, such as
    heat or a background job, spreads over every variant.
    """
    host = host or Systemd()
    runs: list[Run] = []
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    await out.mkdir(parents=True, exist_ok=True)
    try:
        for n in range(boots):
            for name, config in variants.items():
                here = out / name / f"boot-{n}"
                await here.mkdir(parents=True, exist_ok=True)
                log.info("%s boot %d", name, n)
                await boot(host, config, connect)
                meta = {
                    "variant": name,
                    "config": config,
                    "qemu": json.loads(await anyio.Path(config).read_text())["qemu"],
                    **await guest_facts(connect),
                }
                await (here / "meta.json").write_text(json.dumps(meta, indent=1))
                await anyio.sleep(settle)
                for bench in suite:
                    log.info("%s boot %d: %s", name, n, bench.name)
                    before = await host.stats()
                    run = await run_benchmark(
                        connect,
                        bench,
                        variant=name,
                        boot=n,
                        out=here,
                        tag=f"{stamp}-{name}-{n}",
                    )
                    after = await host.stats()
                    # pages_* are levels, not counters: keep `after` too.
                    kvm = {"delta": delta(before, after), "after": after}
                    await (here / f"{bench.name}.kvm.json").write_text(
                        json.dumps(kvm, indent=1)
                    )
                    runs.append(run)
                    async with await anyio.open_file(out / "results.jsonl", "a") as f:
                        await f.write(json.dumps(asdict(run)) + "\n")
    finally:
        with anyio.CancelScope(shield=True):
            await host.stop()
            await host.use(None)
    return runs
