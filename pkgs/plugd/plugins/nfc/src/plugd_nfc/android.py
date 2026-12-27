"""Android owns the reader by default; plugd takes it only while a client holds it."""

from __future__ import annotations

import logging
from typing import Protocol

import anyio

log = logging.getLogger("plugd.nfc.android")


class Android(Protocol):
    async def disable_nfc(self) -> bool:
        """Turn Android's NFC off; return whether it was running and on."""
        ...

    async def enable_nfc(self) -> None: ...


class Waydroid:
    """Android in Waydroid, switched with ``svc nfc`` in the container."""

    def __init__(self, waydroid: str) -> None:
        self._waydroid = waydroid

    async def _container_running(self) -> bool:
        result = await anyio.run_process([self._waydroid, "status"], check=False)
        return b"Container:\tRUNNING" in result.stdout

    async def _svc(self, verb: str) -> None:
        await anyio.run_process([self._waydroid, "shell", "--", "svc", "nfc", verb])

    async def disable_nfc(self) -> bool:
        if not await self._container_running():
            return False
        await self._svc("disable")
        return True

    async def enable_nfc(self) -> None:
        if await self._container_running():
            await self._svc("enable")


class NoAndroid:
    async def disable_nfc(self) -> bool:
        return False

    async def enable_nfc(self) -> None:
        return
