"""ISO 7816-4 commands to an eMRTD chip, in the clear or under secure messaging."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from plugd_emrtd import tlv
from plugd_emrtd.sm import SecureMessaging, SecureMessagingError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    Transport = Callable[[bytes], Awaitable[bytes]]

OK: Final = b"\x90\x00"
#: The largest read that fits one short answer with secure messaging around it.
READ_CHUNK: Final = 0xDF


class CardError(Exception):
    pass


class ApduError(CardError):
    def __init__(self, what: str, status: bytes) -> None:
        super().__init__(f"{what}: status {status.hex()}")
        self.status = status


def command(header: bytes, data: bytes = b"", le: int | None = None) -> bytes:
    """A short APDU; *le* 256 is sent as 00."""
    apdu = header
    if data:
        apdu += bytes([len(data)]) + data
    if le is not None:
        apdu += bytes([le & 0xFF])
    return apdu


class Card:
    def __init__(self, transport: Transport) -> None:
        self.transport = transport
        self.sm: SecureMessaging | None = None

    async def transmit(self, what: str, header: bytes, data: bytes = b"", le: int | None = None) -> bytes:
        """Send one command and return the answer's data; raise :exc:`ApduError` unless it ends in 9000."""
        if self.sm is None:
            answer = await self.transport(command(header, data, le))
        else:
            sent = self.sm.wrap(header, data, le)
            try:
                answer = self.sm.unwrap(await self.transport(sent))
            except SecureMessagingError as exc:
                raise CardError(f"{what}: {exc}") from exc
        if answer[-2:] != OK:
            raise ApduError(what, answer[-2:])
        return answer[:-2]

    async def select_file(self, fid: int) -> None:
        await self.transmit(f"select file {fid:04x}", b"\x00\xa4\x02\x0c", fid.to_bytes(2))

    async def read_binary(self, offset: int, length: int) -> bytes:
        return await self.transmit(f"read at {offset}", b"\x00\xb0" + offset.to_bytes(2), le=length)

    async def read_file(self, fid: int) -> bytes:
        """Select an elementary file and read all of it, as its outer TLV length says."""
        await self.select_file(fid)
        start = await self.read_binary(0, 4)
        _tag, value_at, length = tlv.header(start + b"\x00" * 4)
        total = value_at + length
        data = start[:total]
        while len(data) < total:
            data += await self.read_binary(len(data), min(READ_CHUNK, total - len(data)))
        return data
