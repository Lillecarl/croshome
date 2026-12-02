"""
The desk's theme for the Catppuccin extension, as a native messaging host.

The domicile-svelte shell writes ~/.local/state/domicile-svelte/theme.json
each time its theme changes. This sends the file once when the extension
connects and again on each change, until the extension disconnects.
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path
from typing import Final

import anyio
import anyio.to_thread
from watchfiles import awatch

THEME: Final = Path.home() / ".local" / "state" / "domicile-svelte" / "theme.json"
# A theme picker's previews change it a few times a second.
DEBOUNCE_MS: Final = 50


def framed(message: bytes) -> bytes:
    """A native message: its length in native byte order, then its JSON."""
    return struct.pack("=I", len(message)) + message


def send(message: bytes) -> None:
    sys.stdout.buffer.write(framed(message))
    sys.stdout.buffer.flush()


async def theme() -> bytes | None:
    """The theme, compact, or None for no file or one being written."""
    try:
        text = await anyio.Path(THEME).read_text()
        return json.dumps(json.loads(text), separators=(",", ":")).encode()
    except FileNotFoundError, json.JSONDecodeError:
        # A write in progress ends with another change.
        return None


async def watch() -> None:
    await anyio.Path(THEME.parent).mkdir(parents=True, exist_ok=True)
    sent: bytes | None = None

    async def update() -> None:
        nonlocal sent
        current = await theme()
        if current is not None and current != sent:
            await anyio.to_thread.run_sync(send, current)
            sent = current

    await update()
    async for changes in awatch(THEME.parent, debounce=DEBOUNCE_MS):
        if any(Path(path) == THEME for _, path in changes):
            await update()


async def main() -> None:
    async with anyio.create_task_group() as group:
        group.start_soon(watch)
        # The extension sends nothing; its end closes stdin.
        await anyio.to_thread.run_sync(sys.stdin.buffer.read)
        group.cancel_scope.cancel()


if __name__ == "__main__":
    anyio.run(main)
