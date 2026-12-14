from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest
from qemuvm.config import OptionalPart, VmConfig
from qemuvm.run import CpuInfo, qemu_argv, start, stop, vcpu_affinity

if TYPE_CHECKING:
    from pathlib import Path


def test_vcpu_affinity() -> None:
    cpus = [CpuInfo(cpu_index=i, thread_id=100 + i) for i in range(3)]
    assert vcpu_affinity(cpus, [0, 6]) == {100: {0}, 101: {6}}


def test_an_optional_part_needs_its_path() -> None:
    glass = OptionalPart(name="looking-glass", path="/dev/kvmfr0", args=["-device", "x"])
    config = VmConfig(
        name="vm", user="u", state_dir="/s", qemu=["-m", "1G"], qmp="/q", optional=[glass]
    )
    assert qemu_argv(config, lambda _: True) == ["-m", "1G", "-device", "x"]
    assert qemu_argv(config, lambda _: False) == ["-m", "1G"]


@pytest.mark.anyio
async def test_start_waits_for_the_socket(tmp_path: Path) -> None:
    sock = tmp_path / "helper.sock"
    script = (
        "import socket, sys, time; time.sleep(0.2);"
        "s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); time.sleep(60)"
    )
    proc = await start(
        "helper", [sys.executable, "-c", script, str(sock)], str(sock), 10
    )
    assert sock.exists()
    await stop(proc)
    assert proc.returncode is not None


@pytest.mark.anyio
async def test_start_fails_when_the_helper_exits(tmp_path: Path) -> None:
    sock = tmp_path / "never.sock"
    with pytest.raises(RuntimeError, match="exited"):
        await start(
            "helper", [sys.executable, "-c", "raise SystemExit(3)"], str(sock), 10
        )


@pytest.mark.anyio
async def test_start_times_out(tmp_path: Path) -> None:
    sock = tmp_path / "never.sock"
    argv = [sys.executable, "-c", "import time; time.sleep(60)"]
    with pytest.raises(TimeoutError):
        await start("helper", argv, str(sock), 0.3)
