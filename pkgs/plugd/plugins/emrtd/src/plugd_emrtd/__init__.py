"""Passports and ID cards (ICAO 9303) for Domicile apps: find the CAN on a photo, then read the chip.

The reader belongs to the nfc plugin. This plugin is a D-Bus client of
it on its own connection, so nfc's holder rules (one holder, released
when it leaves or goes quiet) apply to reads made here as well.
"""

from __future__ import annotations

import datetime
import time
import urllib.request
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Annotated, Final

import anyio
from dbus_fast import DBusError, Message, MessageType, Variant
from dbus_fast.annotations import DBusBytes, DBusDict, DBusSignature
from dbus_fast.service import ServiceInterface, dbus_method

from plugd import Context, Plugin
from plugd.plugin import bus_name, object_path
from plugd_emrtd.card import Card, CardError
from plugd_emrtd.document import Document, WrongPassword, read_document
from plugd_emrtd.holder import Holder, personal_number
from plugd_emrtd.holder import decode as decode_holder
from plugd_emrtd.ocr import Ocr, find_can
from plugd_emrtd.pace import Password
from plugd_emrtd.passive import Authority, Trust, Verdict, load_authority, load_crl, verify

if TYPE_CHECKING:
    from cryptography import x509

INTERFACE: Final = "dev.lillecarl.plugd.Emrtd1"
ERROR_WRONG_CAN: Final = f"{INTERFACE}.Error.WrongCan"
ERROR_WRONG_MRZ: Final = f"{INTERFACE}.Error.WrongMrz"
ERROR_FAILED: Final = f"{INTERFACE}.Error.Failed"
NFC_INTERFACE: Final = "dev.lillecarl.plugd.Nfc1"
SCHEMA: Final = (
    "CREATE TABLE IF NOT EXISTS emrtd_crl (url TEXT PRIMARY KEY, der BLOB NOT NULL, fetched REAL NOT NULL)",
)

Strings = Annotated[list[str], DBusSignature("as")]
#: MRZ candidates: document number and the YYMMDD dates of birth and expiry.
Mrzs = Annotated[list[list[str]], DBusSignature("a(sss)")]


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
            passwords = [Password.can(can) for can in cans]
        except ValueError as exc:
            raise DBusError(ERROR_FAILED, str(exc)) from None
        reading = await self._read(passwords, ERROR_WRONG_CAN)
        return {"can": Variant("s", cans[reading.document.opened]), **reply_body(reading)}

    @dbus_method(name="ReadDocumentMrz")
    async def read_document_mrz(self, candidates: Mrzs) -> DBusDict:
        try:
            passwords = [Password.mrz(*mrz_fields(c)) for c in candidates]
        except ValueError as exc:
            raise DBusError(ERROR_FAILED, str(exc)) from None
        reading = await self._read(passwords, ERROR_WRONG_MRZ)
        return {"mrz": Variant("(sss)", list(candidates[reading.document.opened])), **reply_body(reading)}

    async def _read(self, passwords: list[Password], wrong: str) -> Reading:
        try:
            return await self._plugin.read(passwords)
        except WrongPassword as exc:
            raise DBusError(wrong, str(exc)) from None
        except CardError as exc:
            raise DBusError(ERROR_FAILED, str(exc)) from None


def mrz_fields(candidate: list[str]) -> tuple[str, str, str]:
    """A candidate's document number and dates, checked for shape only; the chip judges the rest."""
    if len(candidate) != 3:
        raise ValueError("an MRZ candidate is a document number and two dates")
    document, birth, expiry = candidate
    if not 1 <= len(document) <= 9 or not document.isalnum():
        raise ValueError("a document number is 1 to 9 letters and digits")
    if not (len(birth) == len(expiry) == 6 and birth.isdigit() and expiry.isdigit()):
        raise ValueError("dates are YYMMDD")
    return document.upper(), birth, expiry


@dataclass(frozen=True, slots=True)
class Reading:
    document: Document
    verdict: Verdict
    holder: Holder


def reply_body(reading: Reading) -> dict[str, Variant]:
    return {
        "files": Variant("a{say}", reading.document.files),
        "verdict": Variant("a{sv}", verdict_body(reading.verdict)),
        "holder": Variant("a{sv}", holder_body(reading.holder)),
    }


def holder_body(holder: Holder) -> dict[str, Variant]:
    """The parts that decoded; a part that did not is absent."""
    body: dict[str, Variant] = {}
    if (mrz := holder.mrz) is not None:
        for key, value in (
            ("document_type", mrz.document_type),
            ("issuer", mrz.issuer),
            ("document_number", mrz.document_number),
            ("surname", mrz.surname),
            ("given_names", mrz.given_names),
            ("nationality", mrz.nationality),
            ("birth", mrz.birth),
            ("sex", mrz.sex.value),
            ("expiry", mrz.expiry),
        ):
            body[key] = Variant("s", value)
        if (number := personal_number(mrz.issuer, mrz.optional)) is not None:
            body["personal_number"] = Variant("s", number)
    if holder.face is not None:
        body["face"] = Variant("ay", holder.face)
    if holder.signature is not None:
        body["signature"] = Variant("ay", holder.signature)
    return body


def verdict_body(verdict: Verdict) -> dict[str, Variant]:
    return {
        "result": Variant("s", verdict.result.value),
        "checks": Variant("a(sss)", [[c.step.value, c.state.value, c.detail] for c in verdict.checks]),
        "signer": Variant("s", verdict.signer),
        "issuer": Variant("s", verdict.issuer),
    }


class Emrtd(Plugin):
    @dataclass(frozen=True, slots=True)
    class Config:
        #: Seconds to wait for a card on the reader.
        poll_seconds: float = 15.0
        #: CPU threads for OCR. Two match the phone's two big cores; more cost time there.
        ocr_threads: int = 2
        #: OCR on the GPU through Vulkan. Slower than the CPU on the Fairphone 4's Adreno 619.
        ocr_gpu: bool = False
        #: Directory of trusted CSCA certificates, DER, one per ``*.der`` file.
        cscas: str = "@cscas@"
        #: Where the CSCAs publish their revocation list. Empty: no revocation check.
        crl_url: str = "http://cert.polisen.se/CSCA/SWE.crl"
        #: Hours a fetched revocation list is used before the next fetch is tried.
        crl_refresh_hours: float = 24.0
        #: Seconds a revocation list fetch may take.
        crl_timeout: float = 10.0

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
        self._authorities: tuple[Authority, ...] | None = None
        self._crl_lock = anyio.Lock()
        self._schema = False
        ctx.export(EmrtdInterface(self))

    async def ocr(self) -> Ocr:
        """The OCR engine, loaded on first use so that a daemon start loads no models."""
        async with self._ocr_lock:
            if self._ocr is None:
                config = self._config
                self._ocr = await anyio.to_thread.run_sync(lambda: Ocr(config.ocr_threads, config.ocr_gpu))
            return self._ocr

    async def read(self, passwords: list[Password]) -> Reading:
        """Read the chip, then verify and decode it while the reader is already free."""
        document = await self._read_card(passwords)
        authorities = await self.authorities()
        trust = Trust(authorities, await self.crl(authorities))
        now = datetime.datetime.now(datetime.UTC)
        passive = await anyio.to_thread.run_sync(verify, document.files, trust, now)
        verdict = replace(passive, checks=(*passive.checks, document.chip))
        self.ctx.log.info("document verified: %s", verdict.result)
        holder = await anyio.to_thread.run_sync(decode_holder, document.files, now.date())
        for problem in holder.problems:
            self.ctx.log.warning("holder details incomplete: %s", problem)
        return Reading(document, verdict, holder)

    async def authorities(self) -> tuple[Authority, ...]:
        if self._authorities is None:
            paths = sorted([p async for p in anyio.Path(self._config.cscas).glob("*.der")])
            self._authorities = tuple([load_authority(await p.read_bytes()) for p in paths])
        return self._authorities

    async def crl(self, authorities: tuple[Authority, ...]) -> x509.CertificateRevocationList | None:
        """The newest trusted revocation list: cached in the store, fetched again once it is old."""
        url = self._config.crl_url
        if not url:
            return None
        async with self._crl_lock:
            store = self.ctx.store
            # Here and not in run(): a ReadDocument can arrive before run() starts.
            if not self._schema:
                for statement in SCHEMA:
                    await store.execute(statement)
                self._schema = True
            cached: x509.CertificateRevocationList | None = None
            fetched = 0.0
            rows = await store.query("SELECT der, fetched FROM emrtd_crl WHERE url = ?", (url,))
            if rows:
                der, when = rows[0]
                if isinstance(der, bytes) and isinstance(when, float):
                    try:
                        cached, fetched = load_crl(der, authorities), when
                    except ValueError as exc:
                        self.ctx.log.warning("cached revocation list refused: %s", exc)
            if cached is not None and time.time() - fetched < self._config.crl_refresh_hours * 3600:
                return cached
            try:
                with anyio.fail_after(self._config.crl_timeout):
                    der = await anyio.to_thread.run_sync(_fetch, url, self._config.crl_timeout, abandon_on_cancel=True)
                fresh = load_crl(der, authorities)
            except (OSError, TimeoutError, ValueError) as exc:
                self.ctx.log.warning("revocation list %s not fetched: %s", url, exc)
                return cached
            if cached is not None and fresh.last_update_utc < cached.last_update_utc:
                self.ctx.log.warning("revocation list %s is older than the cached one", url)
                return cached
            await store.execute(
                "INSERT OR REPLACE INTO emrtd_crl (url, der, fetched) VALUES (?, ?, ?)", (url, der, time.time())
            )
            return fresh

    async def _read_card(self, passwords: list[Password]) -> Document:
        async with self._lock:
            await self._reader.acquire()
            try:
                await self._reader.poll(self._config.poll_seconds)
                return await read_document(Card(self._reader.transceive), passwords)
            finally:
                with anyio.CancelScope(shield=True):
                    await self._reader.release()


def _fetch(url: str, timeout: float) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read()
