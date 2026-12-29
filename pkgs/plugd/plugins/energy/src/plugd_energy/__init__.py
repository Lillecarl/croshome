"""What draws the battery: CPU time per binary, CPU frequency and idle
residency, and SoC sleep, on the power plugin's sample timer.

Each sample stores the change since the one before, so a row is a share of
one interval. The first sample after a start is the baseline and writes
nothing. Rows go through the batched store, as the power plugin's do.

A process that ends between two samples loses its last interval's CPU
time: ``/proc`` forgets it before the next walk. An eBPF exit hook would
keep it (croshome#23, approach 2).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

import anyio
from plugd import Context, Plugin, Stamp, on
from plugd_power.events import Sampled

PROCESS_TABLE: Final = """CREATE TABLE IF NOT EXISTS energy_process (
    boot_id TEXT NOT NULL, boottime_ns INTEGER NOT NULL, wall_ns INTEGER NOT NULL,
    exe TEXT NOT NULL, run_ns INTEGER NOT NULL, wait_ns INTEGER NOT NULL, slices INTEGER NOT NULL)"""
COUNTER_TABLE: Final = """CREATE TABLE IF NOT EXISTS energy_counter (
    boot_id TEXT NOT NULL, boottime_ns INTEGER NOT NULL, wall_ns INTEGER NOT NULL,
    source TEXT NOT NULL, key TEXT NOT NULL, delta INTEGER NOT NULL)"""
INSERT_PROCESS: Final = "INSERT INTO energy_process VALUES (?,?,?,?,?,?,?)"
INSERT_COUNTER: Final = "INSERT INTO energy_counter VALUES (?,?,?,?,?,?)"


class Source(StrEnum):
    """What an ``energy_counter`` row counts, and its unit."""

    #: Time at one frequency of one cpufreq policy, in 10 ms ticks; key ``policy0:768000``.
    CPUFREQ_TICKS = "cpufreq_ticks"
    #: Time in one idle state of one CPU, in µs; key ``cpu0:cpu-sleep-0-1``.
    CPUIDLE_US = "cpuidle_us"
    #: Entries into a subsystem's sleep (``qcom_stats``); key the subsystem.
    SOC_SLEEP_COUNT = "soc_sleep_count"
    #: Time in a subsystem's sleep, in the stats' own ticks; key the subsystem.
    SOC_SLEEP_TICKS = "soc_sleep_ticks"


@dataclass(frozen=True, slots=True)
class Task:
    exe: str
    run_ns: int
    wait_ns: int
    slices: int


@dataclass(slots=True)
class Totals:
    """What the counters held at one sample."""

    boot_id: str = ""
    tasks: dict[int, Task] = field(default_factory=dict)
    counters: dict[tuple[Source, str], int] = field(default_factory=dict)


def schedstat(text: str) -> tuple[int, int, int] | None:
    """Run time (ns), wait time (ns) and slices from ``/proc/<pid>/schedstat``."""
    parts = text.split()
    if len(parts) != 3:
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def task_deltas(
    before: dict[int, Task], after: dict[int, Task]
) -> dict[str, tuple[int, int, int]]:
    """CPU use per binary between two walks. A pid new since *before*, or
    reused by another binary, counts from zero: it started in the interval.
    """
    by_exe: dict[str, tuple[int, int, int]] = {}
    for pid, now in after.items():
        then = before.get(pid)
        if then is None or then.exe != now.exe or then.run_ns > now.run_ns:
            then = Task(now.exe, 0, 0, 0)
        run, wait, slices = (
            now.run_ns - then.run_ns,
            now.wait_ns - then.wait_ns,
            now.slices - then.slices,
        )
        if run <= 0:
            continue
        old = by_exe.get(now.exe, (0, 0, 0))
        by_exe[now.exe] = (old[0] + run, old[1] + wait, old[2] + slices)
    return by_exe


def counter_deltas(
    before: dict[tuple[Source, str], int], after: dict[tuple[Source, str], int]
) -> dict[tuple[Source, str], int]:
    """Each counter's growth; a counter new or reset since *before* is left out."""
    return {
        key: now - then
        for key, now in after.items()
        if (then := before.get(key)) is not None and now > then
    }


def time_in_state(policy: str, text: str) -> dict[tuple[Source, str], int]:
    """``cpufreq/<policy>/stats/time_in_state``: ``<kHz> <ticks>`` per line."""
    found: dict[tuple[Source, str], int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2:
            found[(Source.CPUFREQ_TICKS, f"{policy}:{parts[0]}")] = int(parts[1])
    return found


def qcom_stats(subsystem: str, text: str) -> dict[tuple[Source, str], int]:
    """A ``qcom_stats`` file: ``Count:`` and ``Accumulated Duration:``. An
    empty one (``apss``, ``display``) counts nothing.
    """
    found: dict[tuple[Source, str], int] = {}
    for line in text.splitlines():
        name, _, value = line.partition(":")
        if name.strip() == "Count":
            found[(Source.SOC_SLEEP_COUNT, subsystem)] = int(value)
        elif name.strip() == "Accumulated Duration":
            found[(Source.SOC_SLEEP_TICKS, subsystem)] = int(value)
    return found


async def _read(path: anyio.Path) -> str | None:
    try:
        return await path.read_text()
    except OSError:
        return None


class Energy(Plugin):
    @dataclass(frozen=True, slots=True)
    class Config:
        proc: str = "/proc"
        cpu: str = "/sys/devices/system/cpu"
        qcom_stats: str = "/sys/kernel/debug/qcom_stats"

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        config = ctx.config
        if not isinstance(config, Energy.Config):
            raise TypeError(config)
        self.config = config
        self._totals: Totals | None = None
        self._ready = anyio.Event()

    async def run(self) -> None:
        await self.ctx.store.execute(PROCESS_TABLE)
        await self.ctx.store.execute(COUNTER_TABLE)
        self._ready.set()
        await anyio.sleep_forever()

    @on(Sampled, coalesce=True)
    async def sampled(self, event: Sampled) -> None:
        await self._ready.wait()
        await self.sample(event.when)

    async def sample(self, when: Stamp) -> None:
        totals = Totals(when.boot_id, await self._tasks(), await self._counters())
        before, self._totals = self._totals, totals
        if before is None or before.boot_id != totals.boot_id:
            return
        head = (when.boot_id, when.boottime_ns, when.wall_ns)
        for exe, (run, wait, slices) in task_deltas(before.tasks, totals.tasks).items():
            self.ctx.store.write(INSERT_PROCESS, (*head, exe, run, wait, slices))
        for (source, key), delta in counter_deltas(
            before.counters, totals.counters
        ).items():
            self.ctx.store.write(INSERT_COUNTER, (*head, source.value, key, delta))

    async def _tasks(self) -> dict[int, Task]:
        tasks: dict[int, Task] = {}
        async for entry in anyio.Path(self.config.proc).iterdir():
            if not entry.name.isdigit():
                continue
            text = await _read(entry / "schedstat")
            stat = schedstat(text) if text is not None else None
            if stat is None:
                continue
            try:
                exe = str(await (entry / "exe").readlink())
            except OSError:
                # A kernel thread has no binary: its name, bracketed as ps shows it.
                comm = await _read(entry / "comm")
                if comm is None:
                    continue
                exe = f"[{comm.strip()}]"
            tasks[int(entry.name)] = Task(exe, *stat)
        return tasks

    async def _counters(self) -> dict[tuple[Source, str], int]:
        counters: dict[tuple[Source, str], int] = {}
        cpu = anyio.Path(self.config.cpu)
        async for policy in (cpu / "cpufreq").glob("policy*"):
            text = await _read(policy / "stats" / "time_in_state")
            if text is not None:
                counters |= time_in_state(policy.name, text)
        async for core in cpu.glob("cpu[0-9]*"):
            async for state in (core / "cpuidle").glob("state*"):
                name, time = await _read(state / "name"), await _read(state / "time")
                if name is not None and time is not None:
                    counters[(Source.CPUIDLE_US, f"{core.name}:{name.strip()}")] = int(
                        time
                    )
        stats = anyio.Path(self.config.qcom_stats)
        if await stats.is_dir():
            async for subsystem in stats.iterdir():
                if subsystem.name.endswith("_stats"):
                    continue
                text = await _read(subsystem)
                if text is not None:
                    counters |= qcom_stats(subsystem.name, text)
        return counters
