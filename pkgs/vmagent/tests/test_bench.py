from __future__ import annotations

import contextlib
import json
from typing import TYPE_CHECKING

import anyio
import pytest
from vmagent.host import bench, proxy
from vmagent.protocol import Instance, RemoteError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from vmagent.protocol import Json

pytestmark = pytest.mark.anyio


class Host:
    def __init__(self) -> None:
        self.steps: list[str] = []
        self.exits = 0

    async def stop(self) -> None:
        self.steps.append("stop")

    async def use(self, config: str | None) -> None:
        self.steps.append(f"use {config}")

    async def start(self) -> None:
        self.steps.append("start")

    async def unlock(self) -> None:
        self.steps.append("unlock")

    async def stats(self) -> dict[str, int]:
        self.exits += 10
        return {"exits": self.exits, "pages_2m": 7}


class Agent:
    def __init__(
        self, instance: Instance, log: list[tuple[Instance, list[str]]]
    ) -> None:
        self.instance = instance
        self.log = log

    async def call(
        self, method: str, params: Json | None = None, *, limit: float = 0
    ) -> object:
        if method == "ping":
            return {"instance": str(self.instance)}
        argv = list((params or {})["argv"])  # type: ignore[arg-type]
        self.log.append((self.instance, argv))
        if argv[0] == "nvidia-smi":
            return {"stdout": "RTX 3060, 560.94\n", "exitCode": 0}
        if argv[0] == "fail":
            return {"stdout": "", "exitCode": 3}
        if argv[0] == "boom":
            msg = "guest went away"
            raise ConnectionError(msg)
        return {"stdout": "ok", "exitCode": 0}

    async def push(self, local: anyio.Path, remote: str) -> int:
        self.log.append((self.instance, ["push", str(local), remote]))
        return 0

    async def pull(self, remote: str, local: anyio.Path) -> int:
        await local.write_text(remote)
        return len(remote)


@pytest.fixture
def guest() -> tuple[bench.Connect, list[tuple[Instance, list[str]]]]:
    log: list[tuple[Instance, list[str]]] = []

    @contextlib.asynccontextmanager
    async def connect(instance: Instance) -> AsyncIterator[Agent]:
        yield Agent(instance, log)

    return connect, log  # type: ignore[return-value]


async def test_matrix(guest: tuple[bench.Connect, list], tmp_path: Path) -> None:
    connect, log = guest
    config = tmp_path / "cfg.json"
    config.write_text(json.dumps({"qemu": ["qemu-system-x86_64", "-m", "1G"]}))
    suite = [
        bench.Benchmark(
            name="mem",
            argv=["winsat", "mem", "-xml", "{dir}\\mem.xml"],
            pull=["{dir}\\mem.xml"],
        ),
        bench.Benchmark(name="bad", argv=["fail"]),
    ]
    host = Host()
    out = anyio.Path(tmp_path / "out")
    runs = await bench.matrix(
        {"a": str(config)}, suite, out, boots=2, settle=0, host=host, connect=connect
    )
    assert [(r.boot, r.benchmark, r.exit_code) for r in runs] == [
        (0, "mem", 0),
        (0, "bad", 3),
        (1, "mem", 0),
        (1, "bad", 3),
    ]
    assert host.steps[:4] == ["stop", f"use {config}", "start", "unlock"]
    assert host.steps[-2:] == ["stop", "use None"]
    meta = json.loads(await (out / "a" / "boot-1" / "meta.json").read_text())
    assert meta["gpu"] == "RTX 3060, 560.94"
    assert meta["qemu"][2] == "1G"
    winsat = next(argv for inst, argv in log if argv[0] == "winsat")
    assert winsat[3].startswith(bench.GUEST_DIR) and winsat[3].endswith(
        "\\mem\\mem.xml"
    )
    pulled = await (out / "a" / "boot-0" / "mem" / "mem.xml").read_text()
    assert pulled.endswith("\\mem\\mem.xml")
    lines = (await (out / "results.jsonl").read_text()).splitlines()
    assert len(lines) == 4
    kvm = json.loads(await (out / "a" / "boot-0" / "mem.kvm.json").read_text())
    assert kvm == {
        "delta": {"exits": 10, "pages_2m": 0},
        "after": {"exits": 20, "pages_2m": 7},
    }


def grouped(agent: object) -> bench.Connect:
    """A connect that, like client.connect, runs the call inside a task group."""

    @contextlib.asynccontextmanager
    async def connect(instance: Instance) -> AsyncIterator[object]:
        async with anyio.create_task_group():
            yield agent

    return connect  # type: ignore[return-value]


async def test_until_up_waits_through_proxy_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bench, "PING_GAP", 0)
    tries: list[int] = []

    class Booting:
        async def call(self, method: str) -> object:
            tries.append(1)
            if len(tries) < 3:
                raise RemoteError(proxy.UNAVAILABLE, "not connected")
            return "pong"

    assert await bench.until_up(grouped(Booting()), Instance.SYSTEM, 5) == "pong"  # type: ignore[arg-type]
    assert len(tries) == 3


async def test_until_up_raises_other_remote_errors() -> None:
    class Broken:
        async def call(self, method: str) -> object:
            raise RemoteError("NoSuchMethod", "ping")

    with pytest.RaisesGroup(RemoteError, flatten_subgroups=True):
        await bench.until_up(grouped(Broken()), Instance.SYSTEM, 5)  # type: ignore[arg-type]


def test_kvm_counters_sum_vcpus_and_skip_histograms() -> None:
    vm = [{"provider": "kvm", "stats": [{"name": "pages_2m", "value": 5}]}]
    vcpus = [
        {
            "provider": "kvm",
            "stats": [
                {"name": "exits", "value": 3},
                {"name": "halt_wait_hist", "value": [1, 2]},
                {"name": "guest_mode", "value": True},
            ],
        },
        {"provider": "kvm", "stats": [{"name": "exits", "value": 4}]},
    ]
    assert bench.kvm_counters(vm, vcpus) == {"pages_2m": 5, "exits": 7}


async def test_ends_on_own_config_after_a_failure(
    guest: tuple[bench.Connect, list], tmp_path: Path
) -> None:
    connect, _ = guest
    host = Host()
    with pytest.raises(FileNotFoundError):
        await bench.matrix(
            {"a": str(tmp_path / "missing.json")},
            [],
            anyio.Path(tmp_path / "o"),
            settle=0,
            host=host,
            connect=connect,
        )
    assert host.steps[-2:] == ["stop", "use None"]


async def test_pushes_suite_files_into_the_run_dir(
    guest: tuple[bench.Connect, list], tmp_path: Path
) -> None:
    connect, log = guest
    config = tmp_path / "cfg.json"
    config.write_text(json.dumps({"qemu": ["q"]}))
    text = json.dumps(
        [{"name": "cs2", "argv": ["x", "{dir}\\cs2.ps1"], "push": ["bench/cs2.ps1"]}]
    )
    suite = bench.load_suite(text, anyio.Path("/suite"))
    assert suite[0].push == ["/suite/bench/cs2.ps1"]
    await bench.matrix(
        {"a": str(config)},
        suite,
        anyio.Path(tmp_path / "o"),
        settle=0,
        host=Host(),
        connect=connect,
    )
    push = next(argv for _, argv in log if argv[0] == "push")
    run = next(argv for _, argv in log if argv[0] == "x")
    assert push[1] == "/suite/bench/cs2.ps1"
    assert push[2] == run[1]


async def test_cleanup_runs_after_every_run(
    guest: tuple[bench.Connect, list], tmp_path: Path
) -> None:
    connect, log = guest
    config = tmp_path / "cfg.json"
    config.write_text(json.dumps({"qemu": ["q"]}))
    suite = [
        bench.Benchmark(name=name, argv=[name], cleanup=["kill", "{dir}"])
        for name in ("ok", "boom")
    ]
    runs = await bench.matrix(
        {"a": str(config)},
        suite,
        anyio.Path(tmp_path / "o"),
        settle=0,
        host=Host(),
        connect=connect,
    )
    assert runs[1].error == "guest went away"
    ran = [argv[0] for _, argv in log if argv[0] in {"ok", "boom", "kill"}]
    assert ran == ["ok", "kill", "boom", "kill"]
    kill = next(argv for _, argv in log if argv[0] == "kill")
    assert kill[1].endswith("\\ok")


async def test_boots_interleave(
    guest: tuple[bench.Connect, list], tmp_path: Path
) -> None:
    connect, _ = guest
    configs = {}
    for name in ("a", "b"):
        configs[name] = str(tmp_path / f"{name}.json")
        (tmp_path / f"{name}.json").write_text(json.dumps({"qemu": [name]}))
    host = Host()
    await bench.matrix(
        configs,
        [],
        anyio.Path(tmp_path / "o"),
        boots=2,
        settle=0,
        host=host,
        connect=connect,
    )
    used = [s.removeprefix("use ") for s in host.steps if s.startswith("use ")]
    assert used == [configs["a"], configs["b"], configs["a"], configs["b"], "None"]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
