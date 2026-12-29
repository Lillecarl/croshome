"""What drew most: a JSON summary of a copy of plugd's database.

``plugd-energy-report plugd.sqlite --hours 1`` prints the binaries by CPU
time, each cpufreq policy's time per frequency, the share of CPU time in
each idle state, and which SoC subsystems slept, over the last *hours*.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from plugd_energy import Source

NS_PER_S = 1_000_000_000


def report(db: sqlite3.Connection, hours: float, top: int) -> dict[str, object]:
    (newest,) = db.execute("SELECT max(wall_ns) FROM energy_process").fetchone()
    if newest is None:
        return {"error": "no energy rows"}
    since = newest - int(hours * 3600 * NS_PER_S)
    processes = db.execute(
        "SELECT exe, sum(run_ns), sum(wait_ns), sum(slices) FROM energy_process"
        " WHERE wall_ns > ? GROUP BY exe ORDER BY sum(run_ns) DESC",
        (since,),
    ).fetchall()
    total = sum(run for _, run, _, _ in processes) or 1
    counters: dict[str, dict[str, int]] = {}
    for source, key, delta in db.execute(
        "SELECT source, key, sum(delta) FROM energy_counter WHERE wall_ns > ? GROUP BY source, key",
        (since,),
    ):
        counters.setdefault(source, {})[key] = delta
    return {
        "hours": hours,
        "cpu_s": round(total / NS_PER_S, 1),
        "processes": [
            {
                "exe": exe,
                "cpu_s": round(run / NS_PER_S, 2),
                "share": round(run / total, 3),
                "wakeups": slices,
            }
            for exe, run, _wait, slices in processes[:top]
        ],
        "cpufreq_s": {
            key: ticks / 100
            for key, ticks in sorted(counters.get(Source.CPUFREQ_TICKS, {}).items())
        },
        "cpuidle_s": {
            key: us / 1e6
            for key, us in sorted(counters.get(Source.CPUIDLE_US, {}).items())
        },
        "soc_sleeps": counters.get(Source.SOC_SLEEP_COUNT, {}),
        "soc_sleep_ticks": counters.get(Source.SOC_SLEEP_TICKS, {}),
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="plugd-energy-report", description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--hours", type=float, default=1.0)
    parser.add_argument("--top", type=int, default=15)
    args = parser.parse_args()
    db = sqlite3.connect(f"file:{args.database}?mode=ro", uri=True)
    try:
        json.dump(report(db, args.hours, args.top), sys.stdout, indent=2)
    finally:
        db.close()
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
