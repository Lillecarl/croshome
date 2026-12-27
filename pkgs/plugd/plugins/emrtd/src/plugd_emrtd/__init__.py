"""Passports and ID cards (ICAO 9303) for Domicile apps: find the CAN on a photo, then read the chip.

The reader belongs to the nfc plugin. This plugin is a D-Bus client of
it on its own connection, so nfc's holder rules (one holder, released
when it leaves or goes quiet) apply to reads made here as well.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final

import anyio
from dbus_fast import DBusError, Message, MessageType, Variant
from dbus_fast.annotations import DBusBytes, DBusDict, DBusSignature
from dbus_fast.service import ServiceInterface, dbus_method

from plugd import Context, Plugin
from plugd.plugin import bus_name, object_path
from plugd_emrtd.card import Card, CardError
from plugd_emrtd.document import Document, WrongCan, read_document
from plugd_emrtd.ocr import Ocr, find_can

INTERFACE: Final = "dev.lillecarl.plugd.Emrtd1"
ERROR_WRONG_CAN: Final = f"{INTERFACE}.Error.WrongCan"
ERROR_FAILED: Final = f"{INTERFACE}.Error.Failed"
NFC_INTERFACE: Final = "dev.lillecarl.plugd.Nfc1"

Strings = Annotated[list[str], DBusSignature("as")]


class NfcReader:
    """The nfc plugin's reader, called over D-Bus as this plugin's own bus name."""

    def __init__(self, ctx: Context) -> None:
        self._bus = ctx.bus

    async def _call(self, member: str, signature: str = "", body: list[object] | None = None) -> list[object]:
        reply = await self._bus.call(
            Message(
                destination=bus_name("nfc"),
                path=object_path("nfc"),
                interface=NFC_INTERFACE,
                member=member,
                signature=signature,
                body=body or [],
            )
        )
        if reply is None:
            raise CardError(f"nfc {member}: no reply")
        if reply.message_type is MessageType.ERROR:
            raise CardError(f"nfc {member}: {reply.error_name}: {reply.body[0] if reply.body else ''}")
        return reply.body

    async def acquire(self) -> None:
        await self._call("Acquire")

    async def release(self) -> None:
        await self._call("Release")

    async def poll(self, seconds: float) -> None:
        await self._call("Poll", "d", [seconds])

    async def transceive(self, apdu: bytes) -> bytes:
        [answer] = await self._call("Transceive", "ay", [apdu])
        if not isinstance(answer, bytes):
            raise CardError(f"nfc Transceive answered {type(answer).__name__}")
        return answer


class EmrtdInterface(ServiceInterface):
    def __init__(self, plugin: Emrtd) -> None:
        super().__init__(INTERFACE)
        self._plugin = plugin

    @dbus_method(name="FindCan")
    async def find_can(self, image: DBusBytes) -> Strings:
        try:
            return await find_can(bytes(image), await self._plugin.ocr())
        except Exception as exc:  # Pillow and OCR fail in many ways on a bad frame; the caller needs only why.
            raise DBusError(ERROR_FAILED, f"cannot read the image: {exc}") from None

    @dbus_method(name="ReadDocument")
    async def read_document(self, cans: Strings) -> DBusDict:
        try:
            document = await self._plugin.read(list(cans))
        except WrongCan as exc:
            raise DBusError(ERROR_WRONG_CAN, str(exc)) from None
        except CardError as exc:
            raise DBusError(ERROR_FAILED, str(exc)) from None
        return {"can": Variant("s", document.can), "files": Variant("a{say}", document.files)}


class Emrtd(Plugin):
    @dataclass(frozen=True, slots=True)
    class Config:
        #: Seconds to wait for a card on the reader.
        poll_seconds: float = 15.0
        #: CPU threads for OCR. Two match the phone's two big cores; more cost time there.
        ocr_threads: int = 2
        #: OCR on the GPU through Vulkan. Slower than the CPU on the Fairphone 4's Adreno 619.
        ocr_gpu: bool = False

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        config = ctx.config
        if not isinstance(config, Emrtd.Config):
            raise TypeError(config)
        self._config = config
        self._reader = NfcReader(ctx)
        self._lock = anyio.Lock()
        self._ocr: Ocr | None = None
        self._ocr_lock = anyio.Lock()
        ctx.export(EmrtdInterface(self))

    async def ocr(self) -> Ocr:
        """The OCR engine, loaded on first use so that a daemon start loads no models."""
        async with self._ocr_lock:
            if self._ocr is None:
                config = self._config
                self._ocr = await anyio.to_thread.run_sync(lambda: Ocr(config.ocr_threads, config.ocr_gpu))
            return self._ocr

    async def read(self, cans: list[str]) -> Document:
        async with self._lock:
            await self._reader.acquire()
            try:
                await self._reader.poll(self._config.poll_seconds)
                return await read_document(Card(self._reader.transceive), cans)
            finally:
                with anyio.CancelScope(shield=True):
                    await self._reader.release()
