from __future__ import annotations

import pytest

from taskboard.model import Task
from taskboard.source import MemorySource

SAMPLE = (Task(1, "Write the skill"), Task(2, "Test the demo", done=True), Task(3, "Ship it"))


@pytest.fixture
def anyio_backend() -> str:
    # Textual runs on asyncio only; anyio's pytest plugin would also try trio.
    return "asyncio"


@pytest.fixture
def source() -> MemorySource:
    return MemorySource(SAMPLE)
