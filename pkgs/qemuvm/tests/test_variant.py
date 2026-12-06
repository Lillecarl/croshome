from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from qemuvm import variant

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

pytestmark = pytest.mark.anyio


class Systemd:
    def __init__(self, state: str) -> None:
        self.state = state
        self.calls: list[list[str]] = []

    async def __call__(self, args: Sequence[str]) -> str:
        self.calls.append(list(args))
        return self.state if args[0] == "show" else ""


@pytest.fixture
def tree(tmp_path: Path) -> dict[str, Path]:
    store, run_units, units = (tmp_path / d for d in ("store", "run", "etc"))
    for d in (store, run_units, units):
        d.mkdir()
    (units / "qemuvm-win11.service").write_text("")
    config = store / "abc-qemuvm-win11.json"
    config.write_text(
        json.dumps(
            {"name": "win11", "user": "u", "stateDir": "/s", "qemu": ["q"], "qmp": "/q"}
        )
    )
    return {"store": store, "run_units": run_units, "units": units, "config": config}


async def test_set_then_clear(tree: dict[str, Path]) -> None:
    ctl = Systemd("inactive")
    paths = {k: tree[k] for k in ("run_units", "units")}
    drop_in = await variant.set_variant(
        tree["config"], ctl=ctl, store=tree["store"], **paths
    )
    assert drop_in == tree["run_units"] / "qemuvm-win11.service.d" / "variant.conf"
    assert (
        drop_in.read_text()
        == f"[Service]\nEnvironment=QEMUVM_CONFIG={tree['config']}\n"
    )
    assert ctl.calls[-1] == ["daemon-reload"]
    assert await variant.clear_variant("win11", ctl=ctl, **paths)
    assert not drop_in.exists()
    assert not await variant.clear_variant("win11", ctl=ctl, **paths)


async def test_refuses_a_running_vm(tree: dict[str, Path]) -> None:
    with pytest.raises(variant.VariantRefused, match="activating"):
        await variant.set_variant(
            tree["config"],
            ctl=Systemd("activating"),
            store=tree["store"],
            run_units=tree["run_units"],
            units=tree["units"],
        )
    assert not (tree["run_units"] / "qemuvm-win11.service.d").exists()


async def test_refuses_outside_the_store(tree: dict[str, Path], tmp_path: Path) -> None:
    outside = tmp_path / "evil.json"
    outside.write_text(tree["config"].read_text())
    with pytest.raises(variant.VariantRefused, match="not in"):
        await variant.set_variant(outside, ctl=Systemd("inactive"), store=tree["store"])


async def test_link_into_the_store_counts_as_its_target(
    tree: dict[str, Path], tmp_path: Path
) -> None:
    link = tmp_path / "result"
    link.symlink_to(tree["config"])
    drop_in = await variant.set_variant(
        link,
        ctl=Systemd("failed"),
        store=tree["store"],
        run_units=tree["run_units"],
        units=tree["units"],
    )
    assert str(tree["config"]) in drop_in.read_text()


async def test_refuses_unknown_and_odd_names(tree: dict[str, Path]) -> None:
    ctl = Systemd("inactive")
    with pytest.raises(variant.VariantRefused, match="not a unit"):
        await variant.clear_variant("other", ctl=ctl, units=tree["units"])
    with pytest.raises(variant.VariantRefused, match="not a VM name"):
        await variant.clear_variant("../x", ctl=ctl, units=tree["units"])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
