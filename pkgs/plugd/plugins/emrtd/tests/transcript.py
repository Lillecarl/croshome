"""A card that answers a fixed list of APDUs, in order, and refuses anything else."""

from __future__ import annotations


class Transcript:
    def __init__(self, exchanges: list[tuple[str, str]]) -> None:
        self._exchanges = [(bytes.fromhex(c), bytes.fromhex(r)) for c, r in exchanges]
        self._next = 0

    @property
    def done(self) -> bool:
        return self._next == len(self._exchanges)

    async def __call__(self, apdu: bytes) -> bytes:
        if self.done:
            raise AssertionError(f"unexpected APDU after the transcript: {apdu.hex().upper()}")
        expected, answer = self._exchanges[self._next]
        if apdu != expected:
            raise AssertionError(f"APDU {self._next}: sent {apdu.hex().upper()}, expected {expected.hex().upper()}")
        self._next += 1
        return answer
