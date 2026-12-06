"""Run a VM from another config: a /run drop-in that sets the unit's QEMUVM_CONFIG.

Root runs this through sudo, for a user who may not write the drop-in.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Final

import anyio

from .config import load

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    type Systemctl = Callable[[Sequence[str]], Awaitable[str]]

STORE: Final = Path("/nix/store")
RUN_UNITS: Final = Path("/run/systemd/system")
UNITS: Final = Path("/etc/systemd/system")
DROP_IN: Final = "variant.conf"
NAME: Final = re.compile(r"[a-z0-9][a-z0-9-]*")
STOPPED: Final = frozenset({"inactive", "failed"})


class VariantRefused(Exception):
    pass


async def systemctl(args: Sequence[str]) -> str:
    done = await anyio.run_process(["systemctl", *args])
    return done.stdout.decode().strip()


def unit_of(name: str) -> str:
    if not NAME.fullmatch(name):
        msg = f"not a VM name: {name!r}"
        raise VariantRefused(msg)
    return f"qemuvm-{name}.service"


async def _stopped(unit: str, ctl: Systemctl, units: Path) -> None:
    if not await anyio.Path(units / unit).exists():
        msg = f"{unit} is not a unit of this system"
        raise VariantRefused(msg)
    # A running VM would be released with the config it did not start from.
    state = await ctl(["show", "--property=ActiveState", "--value", unit])
    if state not in STOPPED:
        msg = f"{unit} is {state}; stop it first"
        raise VariantRefused(msg)


async def set_variant(
    config: Path,
    *,
    ctl: Systemctl = systemctl,
    store: Path = STORE,
    run_units: Path = RUN_UNITS,
    units: Path = UNITS,
) -> Path:
    """The drop-in written. `config` must be a qemuvm config in the store."""
    real = Path(await anyio.Path(config).resolve())
    if real.parent != store:
        msg = f"{config} is not in {store}"
        raise VariantRefused(msg)
    unit = unit_of(load(real).name)
    await _stopped(unit, ctl, units)
    drop_in = anyio.Path(run_units / f"{unit}.d" / DROP_IN)
    await drop_in.parent.mkdir(parents=True, exist_ok=True)
    await drop_in.write_text(f"[Service]\nEnvironment=QEMUVM_CONFIG={real}\n")
    await ctl(["daemon-reload"])
    return Path(drop_in)


async def clear_variant(
    name: str,
    *,
    ctl: Systemctl = systemctl,
    run_units: Path = RUN_UNITS,
    units: Path = UNITS,
) -> bool:
    """Whether a variant was set."""
    unit = unit_of(name)
    await _stopped(unit, ctl, units)
    drop_in = anyio.Path(run_units / f"{unit}.d" / DROP_IN)
    if not await drop_in.exists():
        return False
    await drop_in.unlink()
    await ctl(["daemon-reload"])
    return True
