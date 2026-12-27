from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

import anyio

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


@dataclass(frozen=True, slots=True)
class Event:
    """Base of every event plugins publish to each other.

    A publisher defines its events as frozen dataclasses in its own package,
    and subscribers import them from there.
    """


@dataclass(frozen=True, slots=True)
class Binding:
    """One ``@on`` hook bound to a plugin instance."""

    event: type[Event]
    coalesce: bool
    call: Callable[[Event], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Delivery:
    binding: Binding
    event: Event


class Mailbox:
    """The bounded queue of hook calls for one plugin.

    A coalesced hook holds at most one pending event: a newer one replaces it
    in place. A full mailbox drops the new delivery, so a slow plugin never
    stalls the publisher or the other plugins.
    """

    def __init__(self, size: int) -> None:
        self._size = size
        self._queue: deque[Delivery] = deque()
        self._wakeup = anyio.Event()
        self.dropped = 0

    def __len__(self) -> int:
        return len(self._queue)

    def put(self, delivery: Delivery) -> bool:
        if delivery.binding.coalesce:
            for index, pending in enumerate(self._queue):
                if pending.binding is delivery.binding:
                    self._queue[index] = delivery
                    return True
        if len(self._queue) >= self._size:
            self.dropped += 1
            return False
        self._queue.append(delivery)
        self._wakeup.set()
        return True

    async def get(self) -> Delivery:
        while not self._queue:
            self._wakeup = anyio.Event()
            await self._wakeup.wait()
        return self._queue.popleft()


class Hub:
    """Routes published events to the mailboxes of running plugins.

    A hook receives an event when the event is an instance of the hook's
    event class, so a hook on a base class sees every subclass.
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, tuple[list[Binding], Mailbox]] = {}

    def attach(self, plugin: str, bindings: list[Binding], mailbox: Mailbox) -> None:
        self._subscribers[plugin] = (bindings, mailbox)

    def detach(self, plugin: str) -> None:
        self._subscribers.pop(plugin, None)

    def publish(self, event: Event) -> int:
        """Queue *event* for every matching hook; return how many accepted it."""
        accepted = 0
        for bindings, mailbox in self._subscribers.values():
            for binding in bindings:
                if isinstance(event, binding.event) and mailbox.put(Delivery(binding, event)):
                    accepted += 1
        return accepted


async def deliver(mailbox: Mailbox) -> None:
    """Run a plugin's hooks one at a time, in arrival order, until cancelled."""
    while True:
        delivery = await mailbox.get()
        await delivery.binding.call(delivery.event)
