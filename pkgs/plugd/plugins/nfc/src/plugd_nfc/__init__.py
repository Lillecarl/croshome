"""The NFC reader for Domicile apps: hand-over from Android, then ISO-DEP APDUs.

Android owns the reader by default. ``Acquire`` turns Android's NFC off
and opens the raw NCI device; ``Release``, or the holder leaving the bus,
closes it and turns Android's NFC back on if it was on.
"""

from __future__ import annotations

import errno
import os
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import anyio
from dbus_fast import DBusError, Message, MessageType, Variant
from dbus_fast.annotations import DBusBytes, DBusDict, DBusDouble, DBusStr
from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_method, dbus_property

from plugd import Context, NoReply, Plugin, caller
from plugd_nfc.android import Android, NoAndroid, Waydroid
from plugd_nfc.nci import Controller, NciError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream

INTERFACE: Final = "dev.lillecarl.plugd.Nfc1"
ERROR_BUSY: Final = f"{INTERFACE}.Error.Busy"
ERROR_NOT_HOLDER: Final = f"{INTERFACE}.Error.NotHolder"
ERROR_FAILED: Final = f"{INTERFACE}.Error.Failed"
ERROR_NO_TAG: Final = f"{INTERFACE}.Error.NoTag"
OPEN_WAIT: Final = 5.0


async def open_device(path: str, wait: float = OPEN_WAIT) -> int:
    """Open *path*, waiting while Android's HAL still has it (EBUSY)."""
    with anyio.fail_after(wait):
        while True:
            try:
                return os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as exc:
                if exc.errno != errno.EBUSY:
                    raise
            # The HAL closes the device some time after `svc nfc disable`
            # returns, and nothing announces it.
            await anyio.sleep(0.1)


class NfcInterface(ServiceInterface):
    def __init__(self, plugin: Nfc) -> None:
        super().__init__(INTERFACE)
        self._plugin = plugin

    @dbus_method(name="Acquire")
    async def acquire(self) -> NoReply:
        await self._plugin.acquire(caller())

    @dbus_method(name="Release")
    async def release(self) -> NoReply:
        self._plugin.require_holder(caller())
        await self._plugin.release()

    @dbus_method(name="Poll")
    async def poll(self, seconds: DBusDouble) -> DBusDict:
        with self._plugin.using(caller()) as controller:
            try:
                with anyio.fail_after(seconds):
                    tag = await controller.poll()
            except TimeoutError:
                raise DBusError(ERROR_NO_TAG, f"no card within {seconds} s") from None
            except NciError as exc:
                raise DBusError(ERROR_FAILED, str(exc)) from None
        return {
            "uid": Variant("ay", tag.uid),
            "protocol": Variant("y", tag.protocol),
            "technology": Variant("y", tag.technology),
        }

    @dbus_method(name="Transceive")
    async def transceive(self, apdu: DBusBytes) -> DBusBytes:
        with self._plugin.using(caller()) as controller:
            try:
                return await controller.transceive(bytes(apdu))
            except NciError as exc:
                raise DBusError(ERROR_FAILED, str(exc)) from None

    @dbus_property(name="Holder", access=PropertyAccess.READ)
    def holder(self) -> DBusStr:
        return self._plugin.holder or ""


class Nfc(Plugin):
    @dataclass(frozen=True, slots=True)
    class Config:
        device: str = "/dev/nci0"
        #: The waydroid program; empty when the machine has no Android to hand over from.
        waydroid: str = ""
        #: Seconds without a call after which the holder loses the reader.
        holder_idle: float = 30.0

    def _android_for(self, config: Nfc.Config) -> Android:
        return Waydroid(config.waydroid) if config.waydroid else NoAndroid()

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        config = ctx.config
        if not isinstance(config, Nfc.Config):
            raise TypeError(config)
        self._config = config
        self._android = self._android_for(config)
        self._lock = anyio.Lock()
        self._fd: int | None = None
        self._controller: Controller | None = None
        self._android_was_on = False
        self.holder: str | None = None
        self._held = anyio.Event()
        self._touched = 0.0
        self._in_flight = 0
        #: One scope per call in flight: a release cancels them before it closes the device.
        self._calls: set[anyio.CancelScope] = set()
        self._quiet = anyio.Event()
        self._quiet.set()
        self._departed: MemoryObjectSendStream[str]
        self._departures: MemoryObjectReceiveStream[str]
        self._departed, self._departures = anyio.create_memory_object_stream[str](16)
        ctx.bus.add_message_handler(self._on_bus_message)
        ctx.export(NfcInterface(self))

    def _on_bus_message(self, msg: Message) -> None:
        if (
            msg.message_type is MessageType.SIGNAL
            and msg.member == "NameOwnerChanged"
            and msg.sender == "org.freedesktop.DBus"
            and msg.body[2] == ""
            and msg.body[0] == self.holder
        ):
            self._departed.send_nowait(msg.body[0])

    async def _match_holder(self, sender: str, *, add: bool) -> None:
        rule = f"type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0='{sender}'"
        await self.ctx.bus.call(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="AddMatch" if add else "RemoveMatch",
                signature="s",
                body=[rule],
            )
        )

    async def _open(self) -> int:
        return await open_device(self._config.device)

    @contextmanager
    def using(self, sender: str) -> Iterator[Controller]:
        """The holder's controller, marked in use for the length of a call; a release cancels the call."""
        controller = self.require_holder(sender)
        if not self._in_flight:
            self._quiet = anyio.Event()
        self._in_flight += 1
        self._touched = anyio.current_time()
        with anyio.CancelScope() as scope:
            self._calls.add(scope)
            try:
                yield controller
            finally:
                self._calls.discard(scope)
                self._in_flight -= 1
                self._touched = anyio.current_time()
                if not self._in_flight:
                    self._quiet.set()
        if scope.cancelled_caught:
            raise DBusError(ERROR_NOT_HOLDER, f"the reader was released during {sender}'s call")

    def require_holder(self, sender: str) -> Controller:
        if self.holder != sender or self._controller is None:
            raise DBusError(ERROR_NOT_HOLDER, f"{sender} does not hold the reader")
        return self._controller

    async def acquire(self, sender: str) -> None:
        async with self._lock:
            if self.holder == sender:
                return
            if self.holder is not None:
                raise DBusError(ERROR_BUSY, f"{self.holder} holds the reader")
            await self._match_holder(sender, add=True)
            self._android_was_on = await self._android.disable_nfc()
            try:
                self._fd = await self._open()
                self._controller = Controller(self._fd)
                await self._controller.start()
            except (OSError, NciError, TimeoutError) as exc:
                await self._close()
                await self._match_holder(sender, add=False)
                raise DBusError(ERROR_FAILED, f"cannot open {self._config.device}: {exc}") from None
            self.holder = sender
            self._touched = anyio.current_time()
            self._held.set()
            self.ctx.log.info("reader acquired by %s", sender)

    async def _close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
        self._fd = None
        self._controller = None
        if self._android_was_on:
            self._android_was_on = False
            await self._android.enable_nfc()

    async def release(self) -> None:
        async with self._lock:
            holder, self.holder = self.holder, None
            if holder is None:
                return
            self._held = anyio.Event()
            # A poll holds the controller until its own deadline: end every call
            # before the device closes under it.
            for scope in self._calls:
                scope.cancel()
            await self._quiet.wait()
            if self._controller is not None:
                with anyio.move_on_after(1):
                    try:
                        await self._controller.idle()
                    except NciError as exc:
                        self.ctx.log.warning("reader did not go idle: %s", exc)
            await self._close()
            await self._match_holder(holder, add=False)
            self.ctx.log.info("reader released by %s", holder)

    async def run(self) -> None:
        async with anyio.create_task_group() as tg:
            tg.start_soon(self._expire)
            await self._watch_departures()

    async def _expire(self) -> None:
        # Each Domicile app document has its own bus connection, so a closed
        # app leaves the bus. An app that hangs while it holds the reader
        # stays on the bus: silence is the only sign, and silence needs a timer.
        while True:
            await self._held.wait()
            deadline = self._touched + self._config.holder_idle
            if self._in_flight or anyio.current_time() < deadline:
                await anyio.sleep_until(max(deadline, anyio.current_time() + 0.01))
                continue
            self.ctx.log.info("holder %s made no call for %s s", self.holder, self._config.holder_idle)
            await self.release()

    async def _watch_departures(self) -> None:
        async for sender in self._departures:
            if sender == self.holder:
                self.ctx.log.info("holder %s left the bus", sender)
                await self.release()

    async def stop(self) -> None:
        await self.release()
