"""Cases for ./pretooluse-list-existing.py.

../../../../list-existing.nix runs this at build time on the built hook, against
a small repository written here.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Final

_REPOSITORY: Final = {
    "store/memo.py": "class Memo[T]:\n    pass\n\n\nclass MemoStats:\n    pass\n",
    "store/pool.py": "class ConnectionPool:\n    pass\n",
    "far/away.py": "class NodeCache:\n    pass\n",
    "far/tests/fake.py": "class FakeCache:\n    pass\n",
    "far/memory.py": "class CgroupMemory:\n    pass\n",
}

# (tool, file, old text, new text, names listed in order, why it is interesting)
CASES: Final = [
    (
        "Write",
        "store/drv.py",
        "",
        "class HashCache:\n",
        ["Memo", "NodeCache"],
        "a synonym, closest first",
    ),
    (
        "Edit",
        "store/drv.py",
        "x = 1",
        "class DrvLRU:\n",
        ["Memo", "NodeCache"],
        "an acronym",
    ),
    (
        "Edit",
        "store/drv.py",
        "x = 1",
        "class Pools(Base):\n",
        ["ConnectionPool"],
        "a plural, another kind",
    ),
    (
        "Edit",
        "store/drv.py",
        "class HashCache:\n",
        "class HashCache:\n    x = 1\n",
        [],
        "not a new class",
    ),
    (
        "Write",
        "store/memo.py",
        "",
        _REPOSITORY["store/memo.py"] + "x = 1\n",
        [],
        "a rewrite of the file",
    ),
    (
        "Edit",
        "store/drv.py",
        "",
        "class CacheError(Exception):\n",
        [],
        "the word is not last",
    ),
    ("Edit", "store/drv.py", "", "class HostMemory:\n", [], "a longer word"),
    ("Edit", "store/drv.py", "", "class PathLock:\n", [], "the first of its kind"),
    ("Edit", "store/drv.py", "", "# a class of HashCache\n", [], "a comment"),
    ("Write", "store/tests/test_x.py", "", "class FakePool:\n", [], "a test"),
    ("Write", "store/notes.md", "", "class HashCache:\n", [], "another language"),
]


def listed(
    hook: str, root: Path, tool: str, file: str, old: str, new: str
) -> list[str]:
    fields = {"file_path": str(root / file)}
    fields |= (
        {"content": new} if tool == "Write" else {"old_string": old, "new_string": new}
    )
    out = subprocess.run(
        [hook],
        input=json.dumps({"tool_name": tool, "tool_input": fields}),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    if not out:
        return []
    answer = json.loads(out)["hookSpecificOutput"]
    if "permissionDecision" in answer:
        raise SystemExit("the hook decides a permission")
    return [
        line.split()[1]
        for line in answer["additionalContext"].splitlines()
        if line.startswith("- ")
    ]


def main() -> None:
    failed = 0
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        (root / ".jj").mkdir()
        for file, text in _REPOSITORY.items():
            (root / file).parent.mkdir(parents=True, exist_ok=True)
            (root / file).write_text(text)
        for tool, file, old, new, expected, why in CASES:
            got = listed(sys.argv[1], root, tool, file, old, new)
            if got != expected:
                failed += 1
                print(f"FAIL {why}: expected {expected}, got {got}", file=sys.stderr)
    if failed:
        raise SystemExit(1)
    print(f"{len(CASES)} cases passed")


if __name__ == "__main__":
    main()
