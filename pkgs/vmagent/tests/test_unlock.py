from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from vmagent.host import unlock

if TYPE_CHECKING:
    from vmagent.protocol import Json

pytestmark = pytest.mark.anyio

LOGONUI = "LogonUI.exe                   812 Console    1     52,104 K\r\n"


class Guest:
    """The system agent and the VM's keyboard: locked until `unlocks_after` keys."""

    def __init__(self, *, unlocks_after: int | None) -> None:
        self.unlocks_after = unlocks_after
        self.keys: list[str] = []

    @property
    def is_locked(self) -> bool:
        return self.unlocks_after is None or len(self.keys) < self.unlocks_after

    async def call(self, method: str, params: Json | None = None) -> object:
        return {"stdout": LOGONUI if self.is_locked else "INFO: No tasks\r\n"}

    async def execute(self, command: str, arguments: Json | None = None) -> object:
        keys = (arguments or {}).get("keys")
        assert command == "send-key"
        assert isinstance(keys, list)
        self.keys.append(keys[0]["data"])
        return {}


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unlock, "CURTAIN", 0.01)
    monkeypatch.setattr(unlock, "KEY_GAP", 0.0)
    monkeypatch.setattr(unlock, "POLL", 0.01)
    monkeypatch.setattr(unlock, "ATTEMPT_WAIT", 0.05)


async def test_pin_that_submits_itself() -> None:
    guest = Guest(unlocks_after=5)
    assert await unlock.unlock(guest, guest, "2468")  # type: ignore[arg-type]
    assert guest.keys == ["esc", "2", "4", "6", "8"]


async def test_pin_that_needs_enter() -> None:
    guest = Guest(unlocks_after=6)
    assert await unlock.unlock(guest, guest, "2468")  # type: ignore[arg-type]
    assert guest.keys == ["esc", "2", "4", "6", "8", "ret"]


async def test_lost_first_typing_types_again() -> None:
    guest = Guest(unlocks_after=11)
    assert await unlock.unlock(guest, guest, "2468")  # type: ignore[arg-type]
    pin = ["esc", "2", "4", "6", "8"]
    assert guest.keys == [*pin, "ret", *pin]


async def test_gives_up_after_attempts() -> None:
    guest = Guest(unlocks_after=None)
    with pytest.raises(TimeoutError, match="2 attempts"):
        await unlock.unlock(guest, guest, "2468", attempts=2)  # type: ignore[arg-type]
    assert len(guest.keys) == 12


async def test_already_unlocked_types_nothing() -> None:
    guest = Guest(unlocks_after=0)
    assert not await unlock.unlock(guest, guest, "2468")  # type: ignore[arg-type]
    assert guest.keys == []


async def test_stays_locked_times_out() -> None:
    guest = Guest(unlocks_after=None)
    with pytest.raises(TimeoutError):
        await unlock.unlock(guest, guest, "2468", limit=0.3)  # type: ignore[arg-type]


async def test_pin_must_be_digits() -> None:
    with pytest.raises(ValueError, match="digits"):
        await unlock.unlock(Guest(unlocks_after=0), Guest(unlocks_after=0), "24a8")  # type: ignore[arg-type]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
