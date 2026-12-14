from __future__ import annotations

from taskboard import model
from taskboard.model import Task

SAMPLE = (Task(1, "Write the skill"), Task(2, "Test the demo", done=True), Task(3, "Ship it"))


def test_add_numbers_after_the_highest_id() -> None:
    tasks = model.add((Task(7, "x"),), "  new  ")
    assert tasks[-1] == Task(8, "new")


def test_add_to_empty_starts_at_one() -> None:
    assert model.add((), "first") == (Task(1, "first"),)


def test_toggle_flips_only_the_named_task() -> None:
    tasks = model.toggle(SAMPLE, 2)
    assert [t.done for t in tasks] == [False, False, False]


def test_remove() -> None:
    assert [t.id for t in model.remove(SAMPLE, 1)] == [2, 3]


def test_matching_ignores_case_and_padding() -> None:
    assert [t.id for t in model.matching(SAMPLE, " TEST ")] == [2]
    assert model.matching(SAMPLE, "") == SAMPLE
