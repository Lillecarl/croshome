from __future__ import annotations

from deskmetrics import parse
from deskmetrics.filesystems import mounts
from deskmetrics.sample import Sample, exposition, labelled


def _by_name(
    samples: list[Sample],
) -> dict[tuple[str, tuple[tuple[str, str], ...]], float]:
    return {(sample.name, sample.labels): sample.value for sample in samples}


def test_cpu_takes_guest_time_out_of_user_time() -> None:
    files = {
        "/proc/stat": [
            "cpu  1000 200 300 4000 50 6 7 8 100 20",
            "cpu0 500 100 150 2000 25 3 4 4 50 10",
            "ctxt 12345",
            "procs_running 3",
        ],
        "/proc/loadavg": ["0.50 0.40 0.30 2/1234 5678"],
    }
    got = _by_name(parse.cpu(files, ticks=100))
    assert got["desk_cpu_seconds_total", (("mode", "user"),)] == 9.0
    assert got["desk_cpu_seconds_total", (("mode", "guest"),)] == 1.2
    assert got["desk_core_busy_seconds_total", (("core", "0"),)] == 7.61
    assert got["desk_context_switches_total", ()] == 12345
    assert got["desk_tasks", (("state", "running"),)] == 3
    assert got["desk_threads", ()] == 1234


def test_memory_splits_as_htop_does() -> None:
    files = {
        "/proc/meminfo": [
            "MemTotal: 1000 kB",
            "MemFree: 100 kB",
            "Buffers: 50 kB",
            "Cached: 300 kB",
            "SReclaimable: 50 kB",
            "Shmem: 20 kB",
            "SwapTotal: 0 kB",
        ]
    }
    got = _by_name(parse.memory(files))
    assert got["desk_memory_bytes", (("kind", "used"),)] == 500 * 1024
    assert got["desk_memory_bytes", (("kind", "cache"),)] == 330 * 1024
    assert not any(name == "desk_swap_total_bytes" for name, _ in got)


def test_sensors_name_drives_and_drop_unconnected_inputs() -> None:
    files = {
        "/sys/class/hwmon/hwmon2/name": ["drivetemp"],
        "/sys/class/hwmon/hwmon2/temp1_input": ["44000"],
        "/sys/class/hwmon/hwmon2/device/block/sdb/size": ["123"],
        "/sys/class/hwmon/hwmon2/device/model": ["SAMSUNG X"],
        "/sys/class/hwmon/hwmon5/name": ["nct6798"],
        "/sys/class/hwmon/hwmon5/temp1_input": ["41000"],
        "/sys/class/hwmon/hwmon5/temp1_label": ["SYSTIN"],
        "/sys/class/hwmon/hwmon5/temp2_input": ["0"],
        "/sys/class/hwmon/hwmon5/fan1_input": ["555"],
    }
    got = _by_name(parse.sensors(files))
    drive = (("chip", "drivetemp"), ("hwmon", "hwmon2"), ("sensor", "sdb SAMSUNG X"))
    assert got["desk_temperature_celsius", drive] == 44.0
    assert (
        got[
            "desk_temperature_celsius",
            (("chip", "nct6798"), ("hwmon", "hwmon5"), ("sensor", "SYSTIN")),
        ]
        == 41.0
    )
    assert (
        "desk_temperature_celsius",
        (("chip", "nct6798"), ("hwmon", "hwmon5"), ("sensor", "temp2")),
    ) not in got
    assert (
        got[
            "desk_fan_rpm",
            (("chip", "nct6798"), ("hwmon", "hwmon5"), ("sensor", "fan1")),
        ]
        == 555.0
    )


def test_a_half_written_file_is_skipped() -> None:
    files = {
        "/run/user/1000/domicile-metrics/vm/name": ["rtx3060"],
        "/run/user/1000/domicile-metrics/vm/gpu_busy_percent": [""],
        "/run/user/1000/domicile-metrics/vm/mem_info_vram_used": ["1024"],
    }
    got = _by_name(parse.gpus(files))
    assert got == {("desk_gpu_memory_used_bytes", (("gpu", "rtx3060"),)): 1024.0}


def test_mounts_keep_each_device_once() -> None:
    text = "/dev/sda1 / btrfs rw 0 0\n/dev/sda1 /home btrfs rw 0 0\nproc /proc proc rw 0 0\n/dev/sdb1 /my\\040disk ext4 rw 0 0\n"
    assert mounts(text) == {"/dev/sda1": "/", "/dev/sdb1": "/my disk"}


def test_exposition_escapes_labels() -> None:
    text = exposition([labelled("m", 1.5, sensor='a "b"\\c')], 42)
    assert text == 'm{sensor="a \\"b\\"\\\\c"} 1.5 42\n'
