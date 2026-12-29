"""An input-method-v2 client: the host's keyboard, as the tests drive it.

Writes one JSON line per ``done`` of the compositor to the log file, and types
what comes as JSON lines on the FIFO: ``{"commit", "preedit", "before", "after"}``.
"""

from __future__ import annotations

import json
import os
import selectors
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from input_method_protocol.input_method_unstable_v2 import ZwpInputMethodManagerV2
from input_method_protocol.wayland import WlSeat
from pywayland.client import Display


@dataclass(slots=True)
class Field:
    active: bool = False
    hint: int = 0
    purpose: int = 0
    text: str | None = None
    cursor: int = 0
    anchor: int = 0
    cause: int = 0
    serial: int = 0


@dataclass(frozen=True, slots=True)
class Edit:
    """``before`` and ``after`` are bytes to delete around the cursor."""

    commit: str | None = None
    preedit: str | None = None
    before: int = 0
    after: int = 0


class InputMethod:
    def __init__(self, display: Display, log: Path) -> None:
        self.field = Field()
        self.log = log
        found = {}

        def on_global(registry, name, interface, version) -> None:
            for kind in (WlSeat, ZwpInputMethodManagerV2):
                if interface == kind.name:
                    found[kind] = registry.bind(name, kind, 1)

        registry = display.get_registry()
        registry.dispatcher["global"] = on_global
        display.roundtrip()
        self.method = found[ZwpInputMethodManagerV2].get_input_method(found[WlSeat])
        on = self.method.dispatcher
        on["activate"] = self.on_activate
        on["deactivate"] = lambda _: setattr(self.field, "active", False)
        on["surrounding_text"] = self.on_surrounding
        on["text_change_cause"] = lambda _, cause: setattr(self.field, "cause", cause)
        on["content_type"] = self.on_content_type
        on["done"] = self.on_done
        on["unavailable"] = lambda _: sys.exit("another input method is running")

    def on_activate(self, _) -> None:
        self.field = Field(active=True, serial=self.field.serial)

    def on_surrounding(self, _, text: str, cursor: int, anchor: int) -> None:
        self.field.text = text
        self.field.cursor = cursor
        self.field.anchor = anchor

    def on_content_type(self, _, hint: int, purpose: int) -> None:
        self.field.hint = hint
        self.field.purpose = purpose

    def on_done(self, _) -> None:
        self.field.serial += 1
        with self.log.open("a") as log:
            log.write(json.dumps(asdict(self.field)) + "\n")

    def type(self, edit: Edit) -> None:
        if edit.before or edit.after:
            self.method.delete_surrounding_text(edit.before, edit.after)
        if edit.commit is not None:
            self.method.commit_string(edit.commit)
        if edit.preedit is not None:
            size = len(edit.preedit.encode())
            self.method.set_preedit_string(edit.preedit, size, size)
        self.method.commit(self.field.serial)


def main() -> None:
    log, fifo = Path(sys.argv[1]), Path(sys.argv[2])
    log.write_text("")
    if not fifo.exists():
        os.mkfifo(fifo)
    with Display() as display:
        method = InputMethod(display, log)
        display.roundtrip()
        # Read and write: a reader alone sees the end of file after each writer.
        edits = os.open(fifo, os.O_RDWR)
        wait = selectors.DefaultSelector()
        wait.register(display.get_fd(), selectors.EVENT_READ)
        wait.register(edits, selectors.EVENT_READ)
        while True:
            display.flush()
            for key, _ in wait.select():
                if key.fd == edits:
                    # A write under PIPE_BUF arrives whole.
                    for line in os.read(edits, 65536).splitlines():
                        method.type(Edit(**json.loads(line)))
                else:
                    display.dispatch(block=True)


if __name__ == "__main__":
    main()
