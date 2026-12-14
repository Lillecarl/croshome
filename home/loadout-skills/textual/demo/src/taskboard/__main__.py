from __future__ import annotations

import os
import sys
from pathlib import Path

import anyio

from .app import TaskBoard
from .source import JsonFileSource


def main() -> None:
    if len(sys.argv) > 1:
        path = anyio.Path(sys.argv[1])
    else:
        state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
        path = anyio.Path(state) / "taskboard/tasks.json"
    TaskBoard(JsonFileSource(path)).run()


if __name__ == "__main__":
    main()
