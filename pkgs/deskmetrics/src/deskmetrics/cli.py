"""Reads the system monitor's counters every few seconds and pushes them to
VictoriaMetrics' Prometheus import, each stamped with the moment it was read.

`--print` prints one sample instead, as the import would receive it.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import anyio
import httpx

from . import files, filesystems, parse
from .push import push
from .sample import Sample, exposition


@dataclass(frozen=True, slots=True)
class Options:
    url: str
    every: float
    filesystems_every: float
    runtime_dir: Path | None
    once: bool


def _options(argv: list[str] | None) -> Options:
    parser = argparse.ArgumentParser(prog="deskmetrics", description=__doc__)
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8428/api/v1/import/prometheus?extra_label=job=desk",
        help="where to push",
    )
    parser.add_argument(
        "--every",
        type=float,
        default=2.0,
        help="seconds between samples (the monitor's own: 2)",
    )
    parser.add_argument(
        "--filesystems-every",
        type=float,
        default=30.0,
        help="seconds between filesystem reads",
    )
    parser.add_argument(
        "--runtime-dir",
        type=Path,
        default=Path(os.environ["XDG_RUNTIME_DIR"])
        if "XDG_RUNTIME_DIR" in os.environ
        else None,
        help="holds domicile-metrics/, sensors other programs write (default: $XDG_RUNTIME_DIR)",
    )
    parser.add_argument(
        "--print",
        dest="once",
        action="store_true",
        help="print one sample to stdout, push nothing",
    )
    parsed = parser.parse_args(argv)
    return Options(
        parsed.url,
        parsed.every,
        parsed.filesystems_every,
        parsed.runtime_dir,
        parsed.once,
    )


async def _sample(globs: tuple[str, ...], ticks: int) -> list[Sample]:
    read = await anyio.to_thread.run_sync(files.read, globs)
    return parse.collect(read, ticks)


async def _run(options: Options) -> None:
    globs = files.patterns(options.runtime_dir)
    ticks = files.clock_ticks()
    if options.once:
        samples = await _sample(globs, ticks) + await filesystems.read()
        sys.stdout.write(exposition(samples, time.time_ns() // 1_000_000))
        return

    failing = False
    disks_read = -options.filesystems_every
    async with httpx.AsyncClient(timeout=options.every) as client:
        # Polled: the kernel tells nobody when a counter moves. On a fixed grid, so samples stay `every` apart however long one takes.
        next_at = time.monotonic()
        while True:
            stamp = time.time_ns() // 1_000_000
            samples = await _sample(globs, ticks)
            if time.monotonic() - disks_read >= options.filesystems_every:
                samples += await filesystems.read()
                disks_read = time.monotonic()
            failing = await push(
                client, options.url, exposition(samples, stamp), failing
            )
            next_at += options.every
            # Behind, as after a suspend: skip the missed ones.
            if next_at < time.monotonic():
                next_at = time.monotonic() + options.every
            await anyio.sleep_until(next_at)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(name)s: %(message)s")
    anyio.run(_run, _options(argv))
