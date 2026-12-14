"""Where tasks come from. The app takes a source, so a test hands it a fake."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Protocol

import anyio

from .model import Task


class SourceError(Exception):
    pass


class TaskSource(Protocol):
    async def load(self) -> tuple[Task, ...]: ...

    async def save(self, tasks: tuple[Task, ...]) -> None: ...


class MemorySource:
    """In-memory fake. `gate`, when given, holds `load` until a test sets it,
    so the app's loading state is observable instead of over before it draws."""

    def __init__(
        self, tasks: tuple[Task, ...] = (), *, fail: bool = False, gate: anyio.Event | None = None
    ) -> None:
        self.tasks = tasks
        self.fail = fail
        self.gate = gate
        self.saves = 0

    async def load(self) -> tuple[Task, ...]:
        if self.gate is not None:
            await self.gate.wait()
        if self.fail:
            raise SourceError("source unavailable")
        return self.tasks

    async def save(self, tasks: tuple[Task, ...]) -> None:
        self.tasks = tasks
        self.saves += 1


class JsonFileSource:
    def __init__(self, path: anyio.Path) -> None:
        self.path = path

    async def load(self) -> tuple[Task, ...]:
        if not await self.path.exists():
            return ()
        try:
            rows = json.loads(await self.path.read_text())
            return tuple(Task(int(r["id"]), str(r["title"]), bool(r["done"])) for r in rows)
        except (ValueError, KeyError, TypeError) as error:
            raise SourceError(f"{self.path}: {error}") from error

    async def save(self, tasks: tuple[Task, ...]) -> None:
        await self.path.parent.mkdir(parents=True, exist_ok=True)
        await self.path.write_text(json.dumps([asdict(t) for t in tasks], indent=2))
