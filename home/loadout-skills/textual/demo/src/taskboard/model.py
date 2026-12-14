"""The task list as plain data: every rule lives here, with no Textual in sight."""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True, slots=True)
class Task:
    id: int
    title: str
    done: bool = False


def add(tasks: tuple[Task, ...], title: str) -> tuple[Task, ...]:
    next_id = max((t.id for t in tasks), default=0) + 1
    return (*tasks, Task(next_id, title.strip()))


def toggle(tasks: tuple[Task, ...], task_id: int) -> tuple[Task, ...]:
    return tuple(replace(t, done=not t.done) if t.id == task_id else t for t in tasks)


def remove(tasks: tuple[Task, ...], task_id: int) -> tuple[Task, ...]:
    return tuple(t for t in tasks if t.id != task_id)


def matching(tasks: tuple[Task, ...], query: str) -> tuple[Task, ...]:
    needle = query.strip().casefold()
    return tuple(t for t in tasks if needle in t.title.casefold())
