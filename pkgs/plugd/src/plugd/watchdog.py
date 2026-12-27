from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import TYPE_CHECKING

import anyio

from plugd.notify import notify

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import FrameType

log = logging.getLogger("plugd.watchdog")


def _blame(frame: FrameType | None, owner: Callable[[str], str | None]) -> tuple[str | None, str]:
    """The plugin whose code is deepest on the stack, and where it is."""
    where = "unknown"
    while frame is not None:
        module = frame.f_globals.get("__name__", "")
        if (plugin := owner(module)) is not None:
            return plugin, f"{frame.f_code.co_filename}:{frame.f_lineno}"
        if where == "unknown":
            where = f"{frame.f_code.co_filename}:{frame.f_lineno}"
        frame = frame.f_back
    return None, where


class LoopWatchdog:
    """Report a blocked event loop and name the plugin that blocks it.

    A task in the loop beats every *interval*. A thread outside the loop sees
    the beat go stale, reads the loop thread's stack and names the plugin
    whose module is deepest on it. Only a thread can look while the loop is
    stuck; the loop cannot report on itself.

    With systemd's ``WatchdogSec`` the beat also sends ``WATCHDOG=1``, so a
    loop that stays stuck gets the service restarted.
    """

    def __init__(
        self,
        owner: Callable[[str], str | None],
        *,
        threshold: float = 1.0,
        interval: float = 0.25,
    ) -> None:
        self._owner = owner
        self._threshold = threshold
        self._interval = interval
        self._beat = time.monotonic()
        self.reports: list[tuple[str | None, float, str]] = []
        usec = os.environ.get("WATCHDOG_USEC")
        self._systemd = usec is not None and os.environ.get("WATCHDOG_PID", str(os.getpid())) == str(os.getpid())

    def _watch(self, loop_thread: int, stop: threading.Event) -> None:
        reported = False
        while not stop.wait(self._interval):
            lag = time.monotonic() - self._beat
            if lag < self._threshold:
                reported = False
                continue
            if reported:
                continue
            reported = True
            plugin, where = _blame(sys._current_frames().get(loop_thread), self._owner)
            self.reports.append((plugin, lag, where))
            log.warning("event loop blocked %.1fs by plugin %s at %s", lag, plugin or "(core)", where)

    async def run(self) -> None:
        stop = threading.Event()
        thread = threading.Thread(
            target=self._watch, args=(threading.get_ident(), stop), name="plugd-watchdog", daemon=True
        )
        thread.start()
        try:
            while True:
                self._beat = time.monotonic()
                if self._systemd:
                    notify("WATCHDOG=1")
                # The beat is the measurement: a late wakeup is the lag.
                await anyio.sleep(self._interval)
        finally:
            stop.set()
