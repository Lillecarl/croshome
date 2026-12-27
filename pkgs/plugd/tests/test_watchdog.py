from __future__ import annotations

import anyio
import pytest
import toyplugins

from plugd.watchdog import LoopWatchdog

pytestmark = pytest.mark.anyio


async def test_the_watchdog_names_the_plugin_that_blocks_the_loop() -> None:
    watchdog = LoopWatchdog(lambda module: "toy" if module == "toyplugins" else None, threshold=0.3, interval=0.05)
    async with anyio.create_task_group() as tg:
        tg.start_soon(watchdog.run)
        await anyio.sleep(0.2)
        toyplugins.block(0.8)
        # The thread reports while the loop is still blocked; this only
        # lets the test see a report it has already made.
        await anyio.sleep(0.2)
        tg.cancel_scope.cancel()
    [(plugin, lag, where)] = watchdog.reports
    assert plugin == "toy"
    assert lag >= 0.3
    assert "toyplugins.py" in where
