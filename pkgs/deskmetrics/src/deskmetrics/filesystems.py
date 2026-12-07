"""Used and total bytes of local filesystems, the monitor's `df` (FILESYSTEMS)."""

from __future__ import annotations

import os

import anyio

from .sample import Sample, labelled

_TIMEOUT = 5.0


def mounts(text: str) -> dict[str, str]:
    """Each block device's first mount point: btrfs mounts one per subvolume."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        source, target, *_ = line.split()
        if source.startswith("/dev/") and source not in found:
            # /proc/mounts writes a space in a path as \040.
            found[source] = target.replace("\\040", " ")
    return found


def _usage(source: str, target: str) -> list[Sample]:
    stat = os.statvfs(target)
    return [
        labelled(
            "desk_filesystem_size_bytes",
            stat.f_blocks * stat.f_frsize,
            device=source,
            mountpoint=target,
        ),
        labelled(
            "desk_filesystem_used_bytes",
            (stat.f_blocks - stat.f_bfree) * stat.f_frsize,
            device=source,
            mountpoint=target,
        ),
    ]


async def read() -> list[Sample]:
    """Each in a thread given up after a while: a dead mount can hang statvfs forever."""
    samples: list[Sample] = []
    text = await anyio.Path("/proc/self/mounts").read_text()
    for source, target in mounts(text).items():
        with anyio.move_on_after(_TIMEOUT):
            try:
                samples += await anyio.to_thread.run_sync(
                    _usage, source, target, abandon_on_cancel=True
                )
            except OSError:
                continue
    return samples
