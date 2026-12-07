"""The files domicile-svelte's monitor reads (packages/bar-monitor/src/metrics.ts)."""

from __future__ import annotations

import glob
import os
from pathlib import Path
from typing import Final

type Files = dict[str, list[str]]

PATTERNS: Final = (
    "/proc/loadavg",
    "/proc/stat",
    "/proc/meminfo",
    "/proc/net/dev",
    "/proc/net/sockstat",
    "/proc/pressure/*",
    "/proc/sys/fs/file-nr",
    "/sys/block/*/stat",
    "/sys/block/*/dm/name",
    "/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq",
    "/sys/class/hwmon/*/name",
    "/sys/class/hwmon/*/*_label",
    "/sys/class/hwmon/*/*_input",
    "/sys/class/hwmon/*/*_average",
    "/sys/class/hwmon/*/device/model",
    "/sys/class/hwmon/*/device/block/*/size",
    "/sys/class/drm/card[0-9]/gt/gt*/rps_act_freq_mhz",
    "/sys/class/drm/card[0-9]/gt/gt*/rc6_residency_ms",
    "/sys/class/drm/card[0-9]/device/gpu_busy_percent",
    "/sys/class/drm/card[0-9]/device/mem_info_vram_used",
    "/sys/class/power_supply/*/capacity",
)


def patterns(runtime_dir: Path | None) -> tuple[str, ...]:
    """With the sensors programs write, such as the Windows VM's GPU."""
    if runtime_dir is None:
        return PATTERNS
    return (*PATTERNS, f"{glob.escape(str(runtime_dir))}/domicile-metrics/*/*")


def read(globs: tuple[str, ...]) -> Files:
    """Every matching file's lines. Globbed each time, as devices come and go.

    Synchronous, for one worker thread a sample: some 200 files, and a thread
    hop for each would cost more than the reads.
    """
    files: Files = {}
    for pattern in globs:
        # Path.glob takes no absolute pattern.
        for path in glob.glob(pattern):  # noqa: PTH207
            try:
                with Path(path).open(encoding="utf-8", errors="replace") as file:
                    files[path] = file.read().splitlines()
            # A sensor that is asleep or gone between the glob and the read.
            except OSError:
                continue
    return files


def clock_ticks() -> int:
    return os.sysconf("SC_CLK_TCK")
