"""JSON lines between the host and the guest agent. No IO.

Request: {"id": 1, "method": "exec", "params": {...}}
Reply:   {"id": 1, "result": ...} or {"id": 1, "error": {"type": ..., "message": ...}}
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

VERSION: Final = 1
# A file read answers in chunks of this many bytes, base64 in the JSON.
CHUNK: Final = 1024 * 1024
MAX_LINE: Final = 4 * CHUNK

# JSON with no fixed shape: each method's params and result are its own.
type Json = dict[str, object]


class Instance(StrEnum):
    """Which agent: SYSTEM from boot, or the logged-in user from logon."""

    SYSTEM = "system"
    USER = "user"


class ProtocolError(Exception):
    """A line that is not a valid message."""


class RemoteError(Exception):
    """The agent answered a request with an error."""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        self.message = message
        super().__init__(f"{kind}: {message}")


@dataclass(frozen=True, slots=True)
class Request:
    id: int
    method: str
    params: Json = field(default_factory=dict)

    def encode(self) -> bytes:
        return _line({"id": self.id, "method": self.method, "params": self.params})


@dataclass(frozen=True, slots=True)
class Reply:
    id: int
    result: object = None
    error: RemoteError | None = None

    def encode(self) -> bytes:
        if self.error is not None:
            body: Json = {"type": self.error.kind, "message": self.error.message}
            return _line({"id": self.id, "error": body})
        return _line({"id": self.id, "result": self.result})

    def unwrap(self) -> object:
        if self.error is not None:
            raise self.error
        return self.result


def _line(message: Json) -> bytes:
    return json.dumps(message, separators=(",", ":")).encode() + b"\n"


def _object(line: bytes) -> Json:
    try:
        message = json.loads(line)
    except ValueError as e:
        raise ProtocolError(str(e)) from e
    if not isinstance(message, dict):
        msg = f"not a JSON object: {line[:80]!r}"
        raise ProtocolError(msg)
    return message


def decode_request(line: bytes) -> Request:
    message = _object(line)
    rid, method, params = (
        message.get("id"),
        message.get("method"),
        message.get("params", {}),
    )
    if (
        not isinstance(rid, int)
        or not isinstance(method, str)
        or not isinstance(params, dict)
    ):
        msg = f"not a request: {line[:80]!r}"
        raise ProtocolError(msg)
    return Request(rid, method, params)


def decode_reply(line: bytes) -> Reply:
    message = _object(line)
    rid = message.get("id")
    if not isinstance(rid, int):
        msg = f"not a reply: {line[:80]!r}"
        raise ProtocolError(msg)
    error = message.get("error")
    if isinstance(error, dict):
        kind, text = error.get("type"), error.get("message")
        return Reply(rid, error=RemoteError(str(kind), str(text)))
    return Reply(rid, result=message.get("result"))
