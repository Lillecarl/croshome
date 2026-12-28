"""PreToolUse hook: names the existing caches when an edit adds a cache class.

The same for queues, pools, retries, locks and limiters. It never refuses: the
edit runs, and the agent gets the list beside the result.
home/agents/shared/autonomy.md is the policy, "Find what exists before a new
one is ordered or written".

Only a Python class whose name ends in such a word counts. In nixidae that was
7 new classes in a month; a match anywhere in the name was 16, the rest errors,
settings and collectors. Messages that order a mechanism are not matched: the
words are in a third of all messages between agents, and "add a ... lock"
patterns match mostly "write lock".

Not seen: a cache that is a plain dict or a decorator, other languages, and an
edit through pyedit or the shell.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Final

_RG: Final = "@rg@"
_RG_SECONDS: Final = 5
_RG_FAILURES: Final = (OSError, subprocess.TimeoutExpired)
_MAX_LISTED: Final = 12

_KINDS: Final = (
    frozenset({"cache", "memo", "lru"}),
    frozenset({"queue"}),
    frozenset({"pool"}),
    frozenset({"retry", "retrier", "backoff"}),
    frozenset({"lock", "mutex", "semaphore"}),
    frozenset({"limiter", "throttle", "debouncer"}),
)

_CLASS: Final = re.compile(r"^[ \t]*class[ \t]+(\w+)", re.MULTILINE)
_WORD: Final = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")


def kind_of(name: str) -> frozenset[str] | None:
    """The kind of mechanism a class name ends in, or None."""
    words = _WORD.findall(name)
    if not words:
        return None
    last = words[-1].lower()
    for kind in _KINDS:
        if last in kind or last.removesuffix("s") in kind:
            return kind
    return None


def is_test(path: Path) -> bool:
    return (
        path.name.startswith("test_")
        or path.name == "conftest.py"
        or "tests" in path.parts
    )


def repository(path: Path) -> Path | None:
    for parent in path.parents:
        if (parent / ".jj").exists() or (parent / ".git").exists():
            return parent
    return None


def shared_parts(one: Path, other: Path) -> int:
    count = 0
    for left, right in zip(one.parts, other.parts, strict=False):
        if left != right:
            break
        count += 1
    return count


def existing(root: Path, near: Path) -> list[tuple[str, Path, int]]:
    """Every mechanism class in the repository, those closest to *near* first."""
    try:
        found = subprocess.run(
            [
                _RG,
                "--no-config",
                "--no-heading",
                "--with-filename",
                "--line-number",
                "--type",
                "py",
                r"^\s*class\s+\w+",
                ".",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_RG_SECONDS,
            check=False,
        ).stdout
    except _RG_FAILURES:
        return []
    rows: list[tuple[str, Path, int]] = []
    for line in found.splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        match = _CLASS.match(parts[2])
        path = Path(parts[0])
        if match and kind_of(match[1]) and not is_test(path):
            rows.append((match[1], path, int(parts[1])))
    return sorted(
        rows, key=lambda row: (-shared_parts(row[1], near), str(row[1]), row[2])
    )


def added(tool: str, fields: dict[str, str], path: Path) -> list[str]:
    """The mechanism classes this call adds to the file."""
    if tool == "Write":
        after = fields.get("content", "")
        before = path.read_text(errors="replace") if path.is_file() else ""
    else:
        after = fields.get("new_string", "")
        before = fields.get("old_string", "")
    old = set(_CLASS.findall(before))
    return [
        name
        for name in dict.fromkeys(_CLASS.findall(after))
        if name not in old and kind_of(name)
    ]


def main() -> None:
    hook_input = json.load(sys.stdin)
    fields = hook_input.get("tool_input", {})
    path = Path(fields.get("file_path", ""))
    if hook_input.get("tool_name") not in {"Edit", "Write"} or path.suffix != ".py":
        return
    root = repository(path)
    if root is None or is_test(path.relative_to(root)):
        return
    names = added(hook_input["tool_name"], fields, path)
    if not names:
        return
    kinds = {kind_of(name) for name in names}
    rows = [
        row
        for row in existing(root, path.relative_to(root))
        if kind_of(row[0]) in kinds and row[0] not in names
    ]
    if not rows:
        return
    listed = "\n".join(
        f"- {name} {where}:{line}" for name, where, line in rows[:_MAX_LISTED]
    )
    more = f"\n- and {len(rows) - _MAX_LISTED} more" if len(rows) > _MAX_LISTED else ""
    context = (
        f"This edit adds {', '.join(names)}. The repository already has, closest first:\n"
        f"{listed}{more}\n"
        "Read the ones that could serve before going on. Use or extend one, or "
        "say in the commit body why none serves (autonomy.md, Find what exists)."
    )
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "additionalContext": context,
                }
            }
        )
    )


if __name__ == "__main__":
    main()
