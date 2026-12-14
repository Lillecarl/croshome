"""The VM's configuration file, which the NixOS module writes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

if TYPE_CHECKING:
    from pathlib import Path


class Model(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", alias_generator=to_camel, validate_by_name=True
    )


class PciDevice(Model):
    address: str = Field(description="0000:09:00.0")
    # None leaves the device on vfio-pci after the VM stops.
    host_driver: str | None = None


class Seed(Model):
    """A file copied into the state directory once, when it is missing there."""

    path: str = Field(description="Relative to the state directory")
    source: str


class Helper(Model):
    """A process QEMU connects to. QEMU starts once `socket` exists."""

    name: str
    argv: list[str]
    socket: str
    # Made before the start: swtpm wants its state directory to exist.
    dirs: list[str] = Field(default_factory=list)


class OptionalPart(Model):
    """QEMU arguments that need `path`, as a device node a module makes. Left out while it is missing."""

    name: str
    path: str
    args: list[str]


class VmConfig(Model):
    name: str
    user: str
    state_dir: str
    pci: list[PciDevice] = Field(default_factory=list)
    # Given to `user` at every start: block devices QEMU opens.
    devices: list[str] = Field(default_factory=list)
    # Stopped before the PCI devices move to vfio-pci, started after they return.
    stop_units: list[str] = Field(default_factory=list)
    # A start is refused while a process holds a path under one of these.
    holders: list[str] = Field(default_factory=list)
    hugepages: int = 0
    compaction_proactiveness: int = 20
    # The host keeps `host_cpus` while the VM runs; `slices` are pinned to them.
    slices: list[str] = Field(default_factory=list)
    host_cpus: str = ""
    all_cpus: str = ""
    seeds: list[Seed] = Field(default_factory=list)
    helpers: list[Helper] = Field(default_factory=list)
    qemu: list[str]
    # After `qemu`, each only while its path exists.
    optional: list[OptionalPart] = Field(default_factory=list)
    qmp: str
    # vcpu_pins[i] is the host CPU of vCPU i. Every other QEMU thread runs on emulator_cpus.
    vcpu_pins: list[int] = Field(default_factory=list)
    emulator_cpus: list[int] = Field(default_factory=list)
    helper_timeout: float = 10


def load(path: Path) -> VmConfig:
    return VmConfig.model_validate_json(path.read_text())
