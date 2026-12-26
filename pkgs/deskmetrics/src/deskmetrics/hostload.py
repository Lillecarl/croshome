"""Who loads this host: CPU, memory and swap by Claude session, and the kernel's
own accounting by control group, pushed to VictoriaMetrics.

A process belongs to the nearest ancestor that is a Claude session, so a test
suite's workers and guests count for the session that started them. The rest
counts for its place in the control group tree.

``--print`` prints one sample instead, as the import would receive it.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import anyio
import httpx

from .push import push
from .sample import Sample, exposition, labelled

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

CGROUPS: Final = Path("/sys/fs/cgroup")
#: Groups with stable names only. A build's or a scope's own group has a new
#: name each time, and a series each would grow without bound.
CGROUP_PATTERNS: Final = (
    "*.slice",
    "system.slice/*.service",
    "system.slice/pynixd.service/builds",
    "kubepods.slice/*.slice",
    "user.slice/user-*.slice",
    "user.slice/user-*.slice/user@*.service/*.slice",
    "user.slice/user-*.slice/user@*.service/app.slice/*.service",
)
#: A program with fewer processes than this gets no series of its own.
MANY: Final = 20


@dataclass(frozen=True, slots=True)
class Process:
    pid: int
    #: With the pid, names one process: pids are used again.
    started: int
    parent: int
    name: str
    state: str
    cpu_ticks: int
    resident_bytes: int
    swap_bytes: int
    cgroup: str


def parse_process(pid: int, stat: str, status: str, cgroup: str) -> Process:
    # The name may hold spaces and parentheses: split at the last one.
    head, _, tail = stat.rpartition(")")
    fields = tail.split()
    sizes = {
        key: int(value.split()[0]) * 1024
        for key, _, value in (line.partition(":") for line in status.splitlines())
        if key in ("VmRSS", "VmSwap")
    }
    return Process(
        pid=pid,
        started=int(fields[19]),
        parent=int(fields[1]),
        name=head.partition("(")[2],
        state=fields[0],
        cpu_ticks=int(fields[11]) + int(fields[12]),
        resident_bytes=sizes.get("VmRSS", 0),
        swap_bytes=sizes.get("VmSwap", 0),
        cgroup=cgroup.strip().rpartition("::")[2],
    )


def place(cgroup: str) -> str:
    """Whose a process is when no session started it."""
    if "/pynixd.service/builds/" in cgroup:
        return "pynixd builds"
    top, _, rest = cgroup.lstrip("/").partition("/")
    if top == "system.slice" and rest:
        return rest.partition("/")[0]
    return top or "kernel"


def owners(
    processes: Mapping[int, Process], sessions: Mapping[int, str]
) -> dict[int, str]:
    found: dict[int, str] = {}
    for pid, process in processes.items():
        at = pid
        seen: set[int] = set()
        while at in processes and at not in sessions and at not in seen:
            seen.add(at)
            at = processes[at].parent
        found[pid] = sessions.get(at) or place(process.cgroup)
    return found


def cpu_spent(
    before: Mapping[int, Process], now: Mapping[int, Process]
) -> dict[int, int]:
    """Ticks each process used since *before*. A new process counts in full."""
    spent: dict[int, int] = {}
    for pid, process in now.items():
        old = before.get(pid)
        same = old is not None and old.started == process.started
        spent[pid] = process.cpu_ticks - (old.cpu_ticks if old and same else 0)
    return spent


def by_owner(
    processes: Mapping[int, Process],
    owned: Mapping[int, str],
    cpu_seconds: Mapping[str, float],
) -> list[Sample]:
    resident: Counter[str] = Counter()
    swapped: Counter[str] = Counter()
    count: Counter[str] = Counter()
    for pid, process in processes.items():
        owner = owned[pid]
        resident[owner] += process.resident_bytes
        swapped[owner] += process.swap_bytes
        count[owner] += 1
    samples: list[Sample] = []
    for owner in count:
        samples += [
            labelled("hostload_owner_resident_bytes", resident[owner], owner=owner),
            labelled("hostload_owner_swap_bytes", swapped[owner], owner=owner),
            labelled("hostload_owner_processes", count[owner], owner=owner),
        ]
    samples += [
        labelled("hostload_owner_cpu_seconds_total", seconds, owner=owner)
        for owner, seconds in cpu_seconds.items()
    ]
    return samples


def by_name(processes: Iterable[Process]) -> list[Sample]:
    """Process counts by state, and by program for the programs with many."""
    listed = list(processes)
    states = Counter(process.state for process in listed)
    names = Counter(process.name for process in listed)
    return [
        labelled("hostload_processes", count, state=state)
        for state, count in states.items()
    ] + [
        labelled("hostload_program_processes", count, program=name)
        for name, count in names.items()
        if count >= MANY
    ]


def parse_cgroup(
    name: str, files: Mapping[str, str], devices: Mapping[str, str]
) -> list[Sample]:
    samples: list[Sample] = []
    for line in files.get("cpu.stat", "").splitlines():
        key, _, value = line.partition(" ")
        if key in ("user_usec", "system_usec"):
            mode = key.removesuffix("_usec")
            samples.append(
                labelled(
                    "hostload_cgroup_cpu_seconds_total",
                    int(value) / 1e6,
                    cgroup=name,
                    mode=mode,
                )
            )
    for file, kind in (("memory.current", "memory"), ("memory.swap.current", "swap")):
        if text := files.get(file, "").strip():
            samples.append(
                labelled("hostload_cgroup_bytes", int(text), cgroup=name, kind=kind)
            )
    # Per device, never summed: a write to a mirrored, encrypted volume counts
    # again at each layer below it.
    for line in files.get("io.stat", "").splitlines():
        number, *fields = line.split()
        for field in fields:
            key, _, value = field.partition("=")
            if direction := {"rbytes": "read", "wbytes": "write"}.get(key):
                samples.append(
                    labelled(
                        "hostload_cgroup_io_bytes_total",
                        int(value),
                        cgroup=name,
                        device=devices.get(number, number),
                        direction=direction,
                    )
                )
    for resource in ("cpu", "memory", "io"):
        for line in files.get(f"{resource}.pressure", "").splitlines():
            kind, *fields = line.split()
            total = next(f for f in fields if f.startswith("total="))
            samples.append(
                labelled(
                    "hostload_cgroup_stalled_seconds_total",
                    int(total.removeprefix("total=")) / 1e6,
                    cgroup=name,
                    resource=resource,
                    kind=kind,
                )
            )
    return samples


CGROUP_FILES: Final = (
    "cpu.stat",
    "memory.current",
    "memory.swap.current",
    "io.stat",
    "cpu.pressure",
    "memory.pressure",
    "io.pressure",
)


def read_processes() -> dict[int, Process]:
    found: dict[int, Process] = {}
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        root = Path(entry.path)
        try:
            stat, status, cgroup = (
                (root / file).read_text(encoding="utf-8", errors="replace")
                for file in ("stat", "status", "cgroup")
            )
        # It ended between the listing and the read.
        except OSError:
            continue
        pid = int(entry.name)
        found[pid] = parse_process(pid, stat, status, cgroup)
    return found


def read_sessions(directory: Path) -> dict[int, str]:
    """Session names by pid, from the files Claude Code keeps, ``<pid>.json``."""
    names: dict[int, str] = {}
    for path in directory.glob("*.json"):
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            names[int(path.stem)] = f"claude: {loaded.get('name') or path.stem}"
        # Gone, half written, or not a session file.
        except OSError, ValueError, AttributeError:
            continue
    return names


def read_devices() -> dict[str, str]:
    """Block device names by ``major:minor``, the device mapper's own where it has one."""
    names: dict[str, str] = {}
    for path in Path("/sys/block").iterdir():
        try:
            number = (path / "dev").read_text(encoding="utf-8").strip()
            mapped = path / "dm/name"
            names[number] = (
                mapped.read_text(encoding="utf-8").strip()
                if mapped.exists()
                else path.name
            )
        # Detached between the listing and the read.
        except OSError:
            continue
    return names


def read_cgroups(root: Path) -> list[Sample]:
    samples: list[Sample] = []
    devices = read_devices()
    for path in sorted({p for pattern in CGROUP_PATTERNS for p in root.glob(pattern)}):
        files: dict[str, str] = {}
        for file in CGROUP_FILES:
            try:
                files[file] = (path / file).read_text(encoding="utf-8")
            # The group ended, or its controller is off.
            except OSError:
                continue
        samples += parse_cgroup(str(path.relative_to(root)), files, devices)
    return samples


class Reader:
    """Keeps each owner's CPU total, which must not fall when a process ends."""

    def __init__(self, sessions: Path) -> None:
        self._sessions = sessions
        self._ticks = os.sysconf("SC_CLK_TCK")
        self._before: dict[int, Process] | None = None
        self._cpu: defaultdict[str, float] = defaultdict(float)

    def read(self) -> list[Sample]:
        """Synchronous, for one worker thread a sample: thousands of small files."""
        processes = read_processes()
        owned = owners(processes, read_sessions(self._sessions))
        if self._before is not None:
            for pid, ticks in cpu_spent(self._before, processes).items():
                self._cpu[owned[pid]] += ticks / self._ticks
        self._before = processes
        return [
            *by_owner(processes, owned, self._cpu),
            *by_name(processes.values()),
            *read_cgroups(CGROUPS),
        ]


@dataclass(frozen=True, slots=True)
class Options:
    url: str
    every: float
    sessions: Path
    once: bool


def _options(argv: list[str] | None) -> Options:
    parser = argparse.ArgumentParser(prog="hostload", description=__doc__)
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8428/api/v1/import/prometheus?extra_label=job=hostload",
        help="where to push",
    )
    parser.add_argument(
        "--every", type=float, default=15.0, help="seconds between samples"
    )
    parser.add_argument(
        "--sessions",
        type=Path,
        default=Path.home() / ".claude/sessions",
        help="where Claude Code keeps its session files",
    )
    parser.add_argument(
        "--print",
        dest="once",
        action="store_true",
        help="print one sample to stdout, push nothing",
    )
    parsed = parser.parse_args(argv)
    return Options(parsed.url, parsed.every, parsed.sessions, parsed.once)


async def _run(options: Options) -> None:
    reader = Reader(options.sessions)
    if options.once:
        samples = await anyio.to_thread.run_sync(reader.read)
        sys.stdout.write(exposition(samples, time.time_ns() // 1_000_000))
        return
    failing = False
    async with httpx.AsyncClient(timeout=options.every) as client:
        # Polled: the kernel tells nobody when a counter moves.
        while True:
            stamp = time.time_ns() // 1_000_000
            samples = await anyio.to_thread.run_sync(reader.read)
            failing = await push(
                client, options.url, exposition(samples, stamp), failing
            )
            await anyio.sleep(options.every)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(name)s: %(message)s")
    anyio.run(_run, _options(argv))
