from __future__ import annotations

from dataclasses import dataclass

import anyio
import pytest

from plugd.events import Binding, Delivery, Event, Hub, Mailbox

pytestmark = pytest.mark.anyio


@dataclass(frozen=True, slots=True)
class Level(Event):
    percent: int


@dataclass(frozen=True, slots=True)
class Critical(Level):
    pass


async def _ignore(_event: Event) -> None:
    return


def _binding(event: type[Event], *, coalesce: bool = False) -> Binding:
    return Binding(event, coalesce, _ignore)


async def test_a_coalesced_hook_keeps_only_the_newest_event() -> None:
    mailbox = Mailbox(8)
    binding = _binding(Level, coalesce=True)
    for percent in (10, 20, 30):
        mailbox.put(Delivery(binding, Level(percent)))
    assert len(mailbox) == 1
    assert (await mailbox.get()).event == Level(30)


async def test_a_full_mailbox_drops_new_deliveries() -> None:
    mailbox = Mailbox(2)
    binding = _binding(Level)
    accepted = [mailbox.put(Delivery(binding, Level(n))) for n in range(3)]
    assert accepted == [True, True, False]
    assert mailbox.dropped == 1
    assert [(await mailbox.get()).event for _ in range(2)] == [Level(0), Level(1)]


async def test_get_waits_for_a_put() -> None:
    mailbox = Mailbox(2)
    got: list[Event] = []

    async def consume() -> None:
        got.append((await mailbox.get()).event)

    async with anyio.create_task_group() as tg:
        tg.start_soon(consume)
        await anyio.wait_all_tasks_blocked()
        assert got == []
        mailbox.put(Delivery(_binding(Level), Level(5)))
    assert got == [Level(5)]


async def test_a_hook_on_a_base_class_sees_subclasses() -> None:
    hub = Hub()
    base, exact = Mailbox(8), Mailbox(8)
    hub.attach("base", [_binding(Level)], base)
    hub.attach("exact", [_binding(Critical)], exact)
    assert hub.publish(Critical(3)) == 2
    assert hub.publish(Level(50)) == 1
    assert (len(base), len(exact)) == (2, 1)
    hub.detach("base")
    assert hub.publish(Level(40)) == 0
