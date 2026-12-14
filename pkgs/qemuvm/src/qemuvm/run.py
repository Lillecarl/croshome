"""The VM's lifetime, as the user: helpers, QEMU, vCPU pinning, a clean shutdown."""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import subprocess
from typing import TYPE_CHECKING, Final

import anyio
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from . import qmp

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from anyio.abc import Process

    from .config import VmConfig

log = logging.getLogger(__name__)

# A helper gets this long to exit after SIGTERM before SIGKILL.
HELPER_GRACE: Final = 5
SOCKET_POLL: Final = 0.05


class CpuInfo(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    cpu_index: int = Field(alias="cpu-index")
    thread_id: int = Field(alias="thread-id")


CPUS: Final = TypeAdapter(list[CpuInfo])


def vcpu_affinity(cpus: Sequence[CpuInfo], pins: Sequence[int]) -> dict[int, set[int]]:
    """Thread id -> host CPUs, for each vCPU that `pins` names."""
    return {c.thread_id: {pins[c.cpu_index]} for c in cpus if c.cpu_index < len(pins)}


async def until_socket(name: str, path: str, proc: Process, limit: float) -> None:
    # Neither swtpm, passt, virtiofsd nor QEMU announce readiness; the socket
    # appearing is the only sign, and nothing notifies it.
    with anyio.fail_after(limit):
        while not await anyio.Path(path).exists():
            if proc.returncode is not None:
                msg = f"{name} exited ({proc.returncode}) before making {path}"
                raise RuntimeError(msg)
            await anyio.sleep(SOCKET_POLL)


async def start(name: str, argv: Sequence[str], socket: str, limit: float) -> Process:
    await anyio.Path(socket).unlink(missing_ok=True)
    log.info("starting %s", name)
    proc = await anyio.open_process(
        argv, stdin=subprocess.DEVNULL, stdout=None, stderr=None
    )
    try:
        await until_socket(name, socket, proc, limit)
    except BaseException:
        with anyio.CancelScope(shield=True):
            await stop(proc)
        raise
    return proc


async def stop(proc: Process) -> None:
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    with anyio.move_on_after(HELPER_GRACE):
        await proc.wait()
        return
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    await proc.wait()


async def powerdown_on_signal(vm: qmp.Qmp) -> None:
    """SIGTERM asks Windows to shut down; systemd's stop timeout is the limit."""
    with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
        async for signum in signals:
            log.info("%s: asking the guest to power down", signal.Signals(signum).name)
            try:
                await vm.execute("system_powerdown")
            except (ConnectionError, qmp.QmpError) as e:
                log.warning("system_powerdown: %s", e)


def qemu_argv(config: VmConfig, present: Callable[[str], bool]) -> list[str]:
    """QEMU's command line: `qemu`, then each optional part whose path is `present`."""
    argv = list(config.qemu)
    for part in config.optional:
        if present(part.path):
            argv += part.args
        else:
            log.info("%s: %s is missing; starting without it", part.name, part.path)
    return argv


async def run(config: VmConfig) -> int:
    """QEMU's exit status."""
    if config.emulator_cpus:
        os.sched_setaffinity(0, config.emulator_cpus)
    procs: list[Process] = []
    try:
        for helper in config.helpers:
            for d in helper.dirs:
                await anyio.Path(d).mkdir(parents=True, exist_ok=True)
            procs.append(
                await start(
                    helper.name, helper.argv, helper.socket, config.helper_timeout
                )
            )
        qemu = await start(
            "qemu", qemu_argv(config, os.path.exists), config.qmp, config.helper_timeout
        )
        procs.append(qemu)
        async with qmp.connect(config.qmp) as vm, anyio.create_task_group() as tg:
            pins = vcpu_affinity(
                CPUS.validate_python(await vm.execute("query-cpus-fast")),
                config.vcpu_pins,
            )
            for tid, cpus in pins.items():
                os.sched_setaffinity(tid, cpus)
            await vm.execute("cont")
            log.info("running, %d vCPUs pinned", len(pins))
            tg.start_soon(powerdown_on_signal, vm)
            status = await qemu.wait()
            tg.cancel_scope.cancel()
    finally:
        with anyio.CancelScope(shield=True):
            for proc in reversed(procs):
                await stop(proc)
    log.info("qemu exited with %d", status)
    return status
