"""Samples from the files the monitor reads. Counters stay raw: `rate()` makes
them per second, as the monitor's `sampleOf` does.

Units are Prometheus' base units: seconds, bytes, hertz, celsius, volts, amps,
watts, joules.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Final, NamedTuple

from .sample import Sample, labelled

if TYPE_CHECKING:
    from .files import Files

_NUMBER: Final = re.compile(r"-?\d+(?:\.\d+)?")
_SKIPPED_BLOCK: Final = re.compile(r"^(loop|ram|sr)\d")
_CPU_SENSORS: Final = ("k10temp", "coretemp")
_CHIP: Final = re.compile(
    r"^((?:/sys/class/hwmon|.*/domicile-metrics)/([^/]+))/([a-z]+)(\d+)_(input|average)$"
)


class _Measure(NamedTuple):
    metric: str
    per: float


# hwmon's prefixes, their metric, and the kernel's units in one of ours.
_SENSORS: Final = {
    "temp": _Measure("desk_temperature_celsius", 1000),
    "fan": _Measure("desk_fan_rpm", 1),
    "in": _Measure("desk_voltage_volts", 1000),
    "curr": _Measure("desk_current_amps", 1000),
    "power": _Measure("desk_power_watts", 1_000_000),
}


def _numbers(text: str) -> list[float]:
    return [float(each) for each in _NUMBER.findall(text)]


def _first(files: Files, path: str) -> str | None:
    lines = files.get(path)
    return lines[0] if lines else None


def _sorted_matches(files: Files, pattern: str) -> list[tuple[re.Match[str], str]]:
    regex = re.compile(pattern)
    found = [
        (match, lines[0] if lines else "")
        for path, lines in files.items()
        if (match := regex.search(path))
    ]
    return sorted(found, key=lambda each: each[0].group(0))


def _valued(files: Files, pattern: str) -> list[tuple[re.Match[str], float]]:
    """Matches whose first line is a number. A program's own file can be read half-written."""
    valued: list[tuple[re.Match[str], float]] = []
    for match, text in _sorted_matches(files, pattern):
        try:
            valued.append((match, float(text)))
        except ValueError:
            continue
    return valued


def cpu(files: Files, ticks: int) -> list[Sample]:
    stat = {
        key: [float(each) for each in rest]
        for key, *rest in (line.split() for line in files.get("/proc/stat", []) if line)
    }
    samples: list[Sample] = []
    total = stat.get("cpu")
    if total is not None and len(total) >= 10:
        user, nice, system, idle, iowait, irq, softirq, steal, guest, guest_nice = (
            total[:10]
        )
        # The kernel counts a guest's time in user and nice too.
        modes = {
            "user": user - guest,
            "nice": nice - guest_nice,
            "system": system,
            "idle": idle,
            "iowait": iowait,
            "irq": irq,
            "softirq": softirq,
            "steal": steal,
            "guest": guest + guest_nice,
        }
        samples += [
            labelled("desk_cpu_seconds_total", value / ticks, mode=mode)
            for mode, value in modes.items()
        ]
    for key, values in stat.items():
        if re.fullmatch(r"cpu\d+", key) and len(values) >= 8:
            user, nice, system, _idle, _iowait, irq, softirq, steal = values[:8]
            busy = user + nice + system + irq + softirq + steal
            samples.append(
                labelled("desk_core_busy_seconds_total", busy / ticks, core=key[3:])
            )
    for key, metric in (
        ("ctxt", "desk_context_switches_total"),
        ("intr", "desk_interrupts_total"),
        ("processes", "desk_forks_total"),
    ):
        if stat.get(key):
            samples.append(labelled(metric, stat[key][0]))
    for key in ("procs_running", "procs_blocked"):
        if stat.get(key):
            samples.append(
                labelled("desk_tasks", stat[key][0], state=key.removeprefix("procs_"))
            )

    for match, value in _valued(files, r"/cpu(\d+)/cpufreq/scaling_cur_freq$"):
        samples.append(
            labelled("desk_core_frequency_hertz", value * 1000, core=match.group(1))
        )

    load = _numbers(_first(files, "/proc/loadavg") or "")
    if len(load) >= 5:
        samples += [
            labelled("desk_load", load[index], period=period)
            for index, period in enumerate(("1m", "5m", "15m"))
        ]
        samples.append(labelled("desk_threads", load[4]))
    return samples


def memory(files: Files) -> list[Sample]:
    info: dict[str, float] = {}
    for line in files.get("/proc/meminfo", []):
        key, _, rest = line.partition(":")
        if numbers := _numbers(rest):
            info[key] = numbers[0] * 1024
    if "MemTotal" not in info:
        return []

    def of(key: str) -> float:
        return info.get(key, 0.0)

    # Split as htop splits it, as the monitor does.
    used = (
        of("MemTotal")
        - of("MemFree")
        - of("Buffers")
        - of("Cached")
        - of("SReclaimable")
    )
    samples = [
        labelled("desk_memory_total_bytes", of("MemTotal")),
        labelled("desk_memory_bytes", used, kind="used"),
        labelled("desk_memory_bytes", of("Shmem"), kind="shared"),
        labelled("desk_memory_bytes", of("Buffers"), kind="buffers"),
        labelled(
            "desk_memory_bytes",
            of("Cached") + of("SReclaimable") - of("Shmem"),
            kind="cache",
        ),
    ]
    if of("SwapTotal") > 0:
        samples += [
            labelled("desk_swap_total_bytes", of("SwapTotal")),
            labelled(
                "desk_swap_bytes",
                of("SwapTotal") - of("SwapFree") - of("SwapCached"),
                kind="used",
            ),
            labelled("desk_swap_bytes", of("SwapCached"), kind="cached"),
        ]
    if of("Zswapped") > 0:
        samples.append(labelled("desk_swap_bytes", of("Zswapped"), kind="zswap"))
    return samples


def disks(files: Files) -> list[Sample]:
    samples: list[Sample] = []
    for match, text in _sorted_matches(files, r"^/sys/block/([^/]+)/stat$"):
        name = match.group(1)
        fields = _numbers(text)
        if _SKIPPED_BLOCK.match(name) or len(fields) < 10:
            continue
        device = _first(files, f"/sys/block/{name}/dm/name") or name
        reads, _, read_sectors, _, writes, _, written_sectors, _, _, busy_ms = fields[
            :10
        ]
        samples += [
            labelled("desk_disk_read_bytes_total", read_sectors * 512, device=device),
            labelled(
                "desk_disk_written_bytes_total", written_sectors * 512, device=device
            ),
            labelled("desk_disk_operations_total", reads, device=device, kind="read"),
            labelled("desk_disk_operations_total", writes, device=device, kind="write"),
            labelled("desk_disk_busy_seconds_total", busy_ms / 1000, device=device),
        ]
    return samples


def network(files: Files) -> list[Sample]:
    samples: list[Sample] = []
    for line in files.get("/proc/net/dev", [])[2:]:
        name, _, rest = line.strip().partition(":")
        fields = _numbers(rest)
        if name == "lo" or len(fields) < 12:
            continue
        for direction, offset in (("received", 0), ("sent", 8)):
            data, packets, errors, drops = fields[offset : offset + 4]
            samples += [
                labelled(
                    "desk_network_bytes_total",
                    data,
                    interface=name,
                    direction=direction,
                ),
                labelled(
                    "desk_network_packets_total",
                    packets,
                    interface=name,
                    direction=direction,
                ),
                labelled(
                    "desk_network_errors_total",
                    errors,
                    interface=name,
                    direction=direction,
                ),
                labelled(
                    "desk_network_drops_total",
                    drops,
                    interface=name,
                    direction=direction,
                ),
            ]
    for line in files.get("/proc/net/sockstat", []):
        protocol, found, rest = line.partition(": inuse ")
        if found and protocol in ("TCP", "UDP") and (numbers := _numbers(rest)):
            samples.append(labelled("desk_sockets", numbers[0], protocol=protocol))
    return samples


def system(files: Files) -> list[Sample]:
    samples: list[Sample] = []
    for match, _ in _sorted_matches(files, r"^/proc/pressure/(\w+)$"):
        for line in files[match.group(0)]:
            scope, _, rest = line.partition(" ")
            total = re.search(r"total=(\d+)", rest)
            if total and scope in ("some", "full"):
                # In microseconds.
                seconds = int(total.group(1)) / 1_000_000
                samples.append(
                    labelled(
                        "desk_pressure_stalled_seconds_total",
                        seconds,
                        resource=match.group(1),
                        scope=scope,
                    )
                )
    if open_files := _numbers(_first(files, "/proc/sys/fs/file-nr") or ""):
        samples.append(labelled("desk_open_files", open_files[0]))
    for match, value in _valued(files, r"^/sys/class/power_supply/([^/]+)/capacity$"):
        samples.append(labelled("desk_battery_percent", value, supply=match.group(1)))
    return samples


def _own_chip(files: Files, directory: str) -> str:
    return _first(files, f"{directory}/name") or directory.rsplit("/", 1)[-1]


def gpus(files: Files) -> list[Sample]:
    samples: list[Sample] = []
    for match, value in _valued(files, r"/(card\d)/gt/(gt\d+)/rps_act_freq_mhz$"):
        samples.append(
            labelled(
                "desk_gpu_frequency_hertz",
                value * 1_000_000,
                gpu=f"{match.group(1)} {match.group(2)}",
            )
        )
    # i915 counts the time asleep (RC6); busy is 1 - rate(this).
    for match, value in _valued(files, r"/(card\d)/gt/(gt\d+)/rc6_residency_ms$"):
        samples.append(
            labelled(
                "desk_gpu_asleep_seconds_total",
                value / 1000,
                gpu=f"{match.group(1)} {match.group(2)}",
            )
        )
    for match, value in _valued(files, r"/(card\d)/device/gpu_busy_percent$"):
        samples.append(labelled("desk_gpu_busy_percent", value, gpu=match.group(1)))
    for match, value in _valued(files, r"/(card\d)/device/mem_info_vram_used$"):
        samples.append(
            labelled("desk_gpu_memory_used_bytes", value, gpu=match.group(1))
        )
    own = r"^(.*/domicile-metrics/[^/]+)/"
    for match, value in _valued(files, own + r"gpu_busy_percent$"):
        samples.append(
            labelled(
                "desk_gpu_busy_percent", value, gpu=_own_chip(files, match.group(1))
            )
        )
    for match, value in _valued(files, own + r"mem_info_vram_used$"):
        samples.append(
            labelled(
                "desk_gpu_memory_used_bytes",
                value,
                gpu=_own_chip(files, match.group(1)),
            )
        )
    for match, value in _valued(files, own + r"freq\d+_input$"):
        samples.append(
            labelled(
                "desk_gpu_frequency_hertz", value, gpu=_own_chip(files, match.group(1))
            )
        )
    return samples


def sensors(files: Files) -> list[Sample]:
    # Each drive is a chip of its own (drivetemp), named by its device and model.
    drives = {
        match.group(
            1
        ): f"{match.group(2)} {_first(files, f'{match.group(1)}/device/model') or ''}".strip()
        for match, _ in _sorted_matches(
            files, r"^(/sys/class/hwmon/hwmon\d+)/device/block/([^/]+)/size$"
        )
    }
    samples: list[Sample] = []
    for match, text in _sorted_matches(files, _CHIP.pattern):
        directory, chip_dir, kind, index, which = match.groups()
        drive = drives.get(directory)
        chip = _first(files, f"{directory}/name") or chip_dir
        sensor = (
            drive
            or _first(files, f"{directory}/{kind}{index}_label")
            or f"{kind}{index}"
        )
        try:
            value = float(text)
        except ValueError:
            continue
        # The directory as well: two chips can share a name.
        labels = {"chip": chip, "hwmon": chip_dir, "sensor": sensor}
        if which == "average":
            labels["stat"] = "average"
        if kind == "energy":
            samples.append(
                labelled("desk_energy_joules_total", value / 1_000_000, **labels)
            )
        elif (measure := _SENSORS.get(kind)) is not None:
            # An unconnected temperature input reads zero or an end of its range.
            if kind == "temp" and not 0 < value < 127_000:
                continue
            samples.append(labelled(measure.metric, value / measure.per, **labels))
    return samples


def cpu_temperature(files: Files) -> float | None:
    """The CPU's own sensor, as the monitor's tooltip shows it."""
    for path, lines in files.items():
        if (
            path.startswith("/sys/class/hwmon/")
            and path.endswith("/name")
            and lines
            and lines[0] in _CPU_SENSORS
        ):
            text = _first(files, path.removesuffix("name") + "temp1_input")
            return None if text is None else float(text) / 1000
    return None


def collect(files: Files, ticks: int) -> list[Sample]:
    samples = [
        *cpu(files, ticks),
        *memory(files),
        *disks(files),
        *network(files),
        *system(files),
        *gpus(files),
        *sensors(files),
    ]
    if (celsius := cpu_temperature(files)) is not None:
        samples.append(labelled("desk_cpu_temperature_celsius", celsius))
    return [sample for sample in samples if math.isfinite(sample.value)]
