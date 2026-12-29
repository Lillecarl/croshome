from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import anyio
from plugd.supervisor import Spec
from plugd.testing import daemon
from plugd_energy import (
    Energy,
    Source,
    Task,
    counter_deltas,
    qcom_stats,
    schedstat,
    task_deltas,
    time_in_state,
)
from plugd_energy.report import report
from plugd_power import Power

if TYPE_CHECKING:
    from pathlib import Path


def test_schedstat_reads_run_wait_and_slices() -> None:
    assert schedstat("6414160120 1014175841 9571\n") == (6414160120, 1014175841, 9571)
    assert schedstat("") is None


def test_task_deltas_sum_per_binary_and_count_a_new_or_reused_pid_from_zero() -> None:
    before = {
        1: Task("/bin/a", 100, 10, 1),
        2: Task("/bin/b", 50, 5, 1),
        3: Task("/bin/a", 7, 0, 1),
    }
    after = {
        1: Task("/bin/a", 160, 15, 3),
        2: Task("/bin/c", 20, 1, 1),
        3: Task("/bin/a", 7, 0, 1),
        4: Task("/bin/a", 30, 2, 2),
    }
    assert task_deltas(before, after) == {"/bin/a": (90, 7, 4), "/bin/c": (20, 1, 1)}


def test_counters_parse_and_grow() -> None:
    freq = time_in_state("policy0", "300000 0\n768000 28028\n")
    assert freq == {
        (Source.CPUFREQ_TICKS, "policy0:300000"): 0,
        (Source.CPUFREQ_TICKS, "policy0:768000"): 28028,
    }
    sleep = qcom_stats(
        "modem",
        "Count: 313\nLast Entered At: 66\nLast Exited At: 66\nAccumulated Duration: 1734\n",
    )
    assert sleep == {
        (Source.SOC_SLEEP_COUNT, "modem"): 313,
        (Source.SOC_SLEEP_TICKS, "modem"): 1734,
    }
    assert qcom_stats("apss", "") == {}
    grown = {
        **freq,
        (Source.CPUFREQ_TICKS, "policy0:768000"): 28100,
        (Source.CPUFREQ_TICKS, "policy6:1"): 5,
    }
    assert counter_deltas(freq, grown) == {(Source.CPUFREQ_TICKS, "policy0:768000"): 72}


def machine(tmp_path: Path) -> dict[str, dict[str, object]]:
    """A battery for the power plugin's timer, one process, one cpufreq policy and a modem's sleep stats."""
    battery = tmp_path / "power_supply" / "qcom_qg"
    battery.mkdir(parents=True)
    for name, value in (
        ("type", "Battery"),
        ("status", "Discharging"),
        ("capacity", "50"),
        ("voltage_now", "3900000"),
    ):
        (battery / name).write_text(f"{value}\n")
    task = tmp_path / "proc" / "42"
    task.mkdir(parents=True)
    (task / "schedstat").write_text("1000 0 1\n")
    (task / "exe").symlink_to("/bin/busy")
    kthread = tmp_path / "proc" / "2"
    kthread.mkdir()
    (kthread / "schedstat").write_text("5 0 1\n")
    (kthread / "comm").write_text("kthreadd\n")
    policy = tmp_path / "cpu" / "cpufreq" / "policy0" / "stats"
    policy.mkdir(parents=True)
    (policy / "time_in_state").write_text("768000 100\n")
    stats = tmp_path / "qcom_stats"
    stats.mkdir()
    (stats / "modem").write_text("Count: 1\nAccumulated Duration: 10\n")
    return {
        "power": {
            "sysfs": str(tmp_path / "power_supply"),
            "backlight": str(tmp_path / "none"),
            "interval": 0.05,
        },
        "energy": {
            "proc": str(tmp_path / "proc"),
            "cpu": str(tmp_path / "cpu"),
            "qcom_stats": str(stats),
        },
    }


async def test_samples_on_the_power_timer_store_the_growth(
    bus_address: str, tmp_path: Path
) -> None:
    settings = machine(tmp_path)
    specs = [
        Spec("power", Power, settings["power"]),
        Spec("energy", Energy, settings["energy"]),
    ]
    async with daemon(bus_address, tmp_path / "state", specs):
        for step in range(1, 11):
            # The power plugin's own timer drives the samples; nothing signals the test.
            await anyio.sleep(0.05)
            (tmp_path / "proc" / "42" / "schedstat").write_text(
                f"{1000 + step * 100} 0 {1 + step}\n"
            )
            (
                tmp_path / "cpu" / "cpufreq" / "policy0" / "stats" / "time_in_state"
            ).write_text(f"768000 {100 + step}\n")
    db = sqlite3.connect(tmp_path / "state" / "plugd.sqlite")
    processes = dict(
        db.execute(
            "SELECT exe, sum(run_ns) FROM energy_process GROUP BY exe"
        ).fetchall()
    )
    counters = dict(
        db.execute("SELECT key, sum(delta) FROM energy_counter GROUP BY key").fetchall()
    )
    summary = report(db, 1.0, 5)
    db.close()
    assert summary["processes"] == [
        {
            "exe": "/bin/busy",
            "cpu_s": 0.0,
            "share": 1.0,
            "wakeups": summary["processes"][0]["wakeups"],
        }
    ]
    assert 0 < processes["/bin/busy"] <= 1000
    assert "[kthreadd]" not in processes
    assert 0 < counters["policy0:768000"] <= 10
    assert "modem" not in counters
