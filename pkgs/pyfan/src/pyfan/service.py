"""The control loop: read, decide, write, report, every `interval` seconds."""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import sys
import time
from dataclasses import asdict
from typing import TYPE_CHECKING

import anyio

from . import config, control, pwm, sensors

if TYPE_CHECKING:
    from .config import Settings

log = logging.getLogger(__name__)


def sd_notify(message: str) -> None:
    """systemd's notify protocol; a no-op outside a Type=notify unit."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.sendto(message.encode(), addr)


def channels(settings: Settings) -> list[int]:
    return sorted(p for f in settings.fans for p in f.pwms)


async def _write_state(state_dir: anyio.Path, state: dict[str, object]) -> None:
    """A failed write is logged, not raised: the file feeds monitoring, and
    losing it must not stop the fans."""
    try:
        await state_dir.mkdir(parents=True, exist_ok=True)
        tmp = state_dir / "state.json.tmp"
        await tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
        await tmp.rename(state_dir / "state.json")
    except OSError as e:
        log.warning("state file in %s: %s", state_dir, e)


async def control_loop(
    settings: Settings, chip: anyio.Path, initial: dict[int, float], dry_run: bool
) -> None:
    reader = sensors.Reader(settings)
    state_dir = anyio.Path(settings.state_dir)
    states = {
        f.name: control.FanState(duty=max(f.floor, max(initial[p] for p in f.pwms)))
        for f in settings.fans
    }
    own: dict[float, set[str]] = {}
    for f in settings.fans:
        for s in f.sensors:
            if s.smoothing is not None:
                own.setdefault(s.smoothing, set()).add(s.source)
    smoothed: dict[str, float] = {}
    windows: dict[str, control.Window] = {}
    spans = {
        a: max(
            s.predict.power_window
            for f in settings.fans
            for s in f.sensors
            if s.predict and a in s.predict.power
        )
        for a in {
            a
            for f in settings.fans
            for s in f.sensors
            if s.predict
            for a in s.predict.power
        }
    }
    written: dict[int, int] = {}
    last_write = -float("inf")
    last: float | None = None
    alarm_was: str | None = None
    while True:
        now = time.monotonic()
        reading = await reader.read()
        dt = settings.interval if last is None else now - last
        last = now
        prev_smoothed = smoothed
        smoothed = control.smooth(prev_smoothed, reading.temps, dt, settings.smoothing)
        for tau, sources in own.items():
            keys = {
                config.smoothed_key(src, tau): reading.temps.get(src) for src in sources
            }
            smoothed |= control.smooth(prev_smoothed, keys, dt, tau)
        power: dict[str, float] = {}
        for a, w in reading.power.items():
            windows[a], held = control.sustained(
                windows.get(a, ()), now, {a: w}, spans.get(a, 0.0)
            )
            power[a] = held[a]
        why: dict[str, str] = {}
        for f in settings.fans:
            t = control.fan_targets(
                f, smoothed, power, states[f.name].duty, settings.fail_duty
            )
            states[f.name] = control.step_fan(states[f.name], t, now, dt, f)
            why[f.name] = t.why + (" (urgent)" if t.urgent else "")
        prev = control.duties(settings, states, None)
        alarm = control.alarm(settings, reading.temps, reading.rpm, prev)
        out = control.duties(settings, states, alarm)
        if alarm != alarm_was:
            (log.error if alarm else log.warning)("alarm: %s", alarm or "cleared")
            alarm_was = alarm
        raw = {ch: pwm.to_raw(d) for ch, d in out.items()}
        if dry_run:
            json.dump(
                {
                    "t": round(now, 1),
                    "duties": {k: round(v, 1) for k, v in out.items()},
                    "why": why,
                    "alarm": alarm,
                },
                sys.stdout,
            )
            sys.stdout.write("\n")
            sys.stdout.flush()
        elif raw != written or now - last_write >= settings.reassert:
            for ch, d in out.items():
                await pwm.write(chip, ch, d)
            if raw != written:
                log.info(
                    "duties %s (%s)",
                    {k: round(v) for k, v in out.items()},
                    "; ".join(f"{k}: {v}" for k, v in why.items()),
                )
            if not written:
                sd_notify("READY=1")
            written, last_write = raw, now
        sd_notify("WATCHDOG=1")
        await _write_state(
            state_dir,
            {
                "time": time.time(),
                "dry_run": dry_run,
                "duties": out,
                "alarm": alarm,
                "fans": {k: asdict(v) | {"why": why[k]} for k, v in states.items()},
                "temps": reading.temps,
                "power": reading.power,
                "power_sustained": power,
                "rpm": reading.rpm,
            },
        )
        await anyio.sleep(max(0.0, settings.interval - (time.monotonic() - now)))


async def run(settings: Settings, dry_run: bool) -> int:
    chip = await pwm.find_chip(settings.chip)
    chs = channels(settings)
    state_dir = anyio.Path(settings.state_dir)
    if not dry_run and await (state_dir / pwm.SAVED).exists():
        restored = await pwm.release(chip, chs, state_dir)
        log.warning("a previous run left the fans held; restored %s", restored)
    saved = await pwm.snapshot(chip, chs)
    initial = {ch: pwm.to_percent(s.value) for ch, s in saved.items()}
    if not dry_run:
        await pwm.take(chip, saved, state_dir)
        log.info("took pwm %s from %s", chs, {ch: s.enable for ch, s in saved.items()})
    try:
        async with anyio.create_task_group() as tg:
            tg.start_soon(control_loop, settings, chip, initial, dry_run)
            with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
                async for sig in signals:
                    log.info("%s, releasing the fans", signal.Signals(sig).name)
                    tg.cancel_scope.cancel()
    finally:
        if not dry_run:
            with anyio.CancelScope(shield=True):
                restored = await pwm.release(chip, chs, state_dir)
                log.info("released: %s", restored)
    return 0
