from __future__ import annotations

import json
from typing import TYPE_CHECKING

from deskmetrics.hostload import (
    Process,
    by_name,
    cpu_spent,
    owners,
    parse_cgroup,
    parse_process,
    place,
    read_sessions,
)
from deskmetrics.sample import labelled

if TYPE_CHECKING:
    from pathlib import Path


def _process(
    pid: int, parent: int, *, ticks: int = 0, started: int = 1, cgroup: str = "/"
) -> Process:
    return Process(pid, started, parent, "x", "S", ticks, 0, 0, cgroup)


def test_a_process_name_may_hold_parentheses_and_spaces() -> None:
    stat = "7 (a) b (c) D 3 7 7 0 -1 0 0 0 0 0 11 22 0 0 20 0 1 0 999 0 0"
    status = "Name:\ta) b (c\nVmRSS:\t   10 kB\nVmSwap:\t    4 kB\n"
    got = parse_process(7, stat, status, "0::/system.slice/x.service\n")
    assert got == Process(
        7, 999, 3, "a) b (c", "D", 33, 10240, 4096, "/system.slice/x.service"
    )


def test_a_kernel_thread_has_no_memory_lines() -> None:
    stat = "2 (kthreadd) S 0 0 0 0 -1 0 0 0 0 0 0 1 0 0 20 0 1 0 5 0 0"
    got = parse_process(2, stat, "Name:\tkthreadd\n", "0::/\n")
    assert (got.resident_bytes, got.swap_bytes, got.cgroup) == (0, 0, "/")


def test_a_guest_counts_for_the_session_that_started_it() -> None:
    processes = {
        10: _process(10, 1),
        11: _process(11, 10),
        12: _process(12, 11, cgroup="/user.slice/guest"),
        20: _process(20, 1, cgroup="/system.slice/pynixd.service/builds/build-1"),
        21: _process(21, 1, cgroup="/system.slice/caddy.service"),
    }
    assert owners(processes, {10: "claude: a"}) == {
        10: "claude: a",
        11: "claude: a",
        12: "claude: a",
        20: "pynixd builds",
        21: "caddy.service",
    }


def test_place_names_the_top_group() -> None:
    assert place("/kubepods.slice/a/b") == "kubepods.slice"
    assert place("/user.slice/user-1000.slice/x") == "user.slice"
    assert place("/") == "kernel"


def test_a_reused_pid_counts_from_zero() -> None:
    before = {1: _process(1, 0, ticks=50), 2: _process(2, 0, ticks=90, started=1)}
    now = {
        1: _process(1, 0, ticks=70),
        2: _process(2, 0, ticks=5, started=8),
        3: _process(3, 0, ticks=4),
    }
    assert cpu_spent(before, now) == {1: 20, 2: 5, 3: 4}


def test_only_programs_with_many_processes_get_a_series() -> None:
    listed = [_process(n, 0) for n in range(20)]
    assert labelled("hostload_program_processes", 20, program="x") in by_name(listed)
    assert by_name(listed[:19]) == [labelled("hostload_processes", 19, state="S")]


def test_cgroup_files() -> None:
    got = parse_cgroup(
        "system.slice",
        {
            "cpu.stat": "usage_usec 3000000\nuser_usec 2000000\nsystem_usec 1000000\n",
            "memory.current": "4096\n",
            "io.stat": "254:0 rbytes=10 wbytes=20 rios=1\n259:0 rbytes=10 wbytes=20 rios=1\n",
            "io.pressure": "some avg10=0.00 avg60=0.00 avg300=0.00 total=1500000\n",
        },
        {"254:0": "root"},
    )
    assert got == [
        labelled(
            "hostload_cgroup_cpu_seconds_total", 2.0, cgroup="system.slice", mode="user"
        ),
        labelled(
            "hostload_cgroup_cpu_seconds_total",
            1.0,
            cgroup="system.slice",
            mode="system",
        ),
        labelled("hostload_cgroup_bytes", 4096, cgroup="system.slice", kind="memory"),
        *(
            labelled(
                "hostload_cgroup_io_bytes_total",
                value,
                cgroup="system.slice",
                device=device,
                direction=direction,
            )
            for device in ("root", "259:0")
            for direction, value in (("read", 10), ("write", 20))
        ),
        labelled(
            "hostload_cgroup_stalled_seconds_total",
            1.5,
            cgroup="system.slice",
            resource="io",
            kind="some",
        ),
    ]


def test_a_half_written_session_file_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "10.json").write_text(json.dumps({"name": "docs"}))
    (tmp_path / "11.json").write_text(json.dumps({"cwd": "/"}))
    (tmp_path / "12.json").write_text("{")
    assert read_sessions(tmp_path) == {10: "claude: docs", 11: "claude: 11"}
