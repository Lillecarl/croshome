"""PreToolUse hook: refuses a ``nix`` command that ``pynix`` has.

home/agents/shared/tools.md is the policy: pynix first, and every fallback to
``nix`` names the pynix issue it exists for.

The command table is nixidae's own ``pynix/pynix/tests/nix_commands.toml``,
which its tests hold to pynix's command tree. ../../../../prefer-pynix.nix puts it
in as JSON, so a command pynix gains is refused here after the next pin move
with no edit to this file. A command the table calls missing, partial or
omitted passes: its issue exists already.

``PYNIX_GAP=<issue>`` in front of the command is the way out, for a flag pynix
lacks or a result it gets wrong. The number is required, so a fallback leaves
an issue behind and can be found in a transcript.

Only command position counts, as in the sibling hooks, whose shell parser this
imports. Commands behind ``ssh``, in a script file or in a program that calls
nix itself are not seen. Every doubt allows: a false refusal costs more than a
miss.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from types import ModuleType

_HERE: Final = Path(__file__).resolve().parent
_COMMANDS: Final = Path("@commands@")

# The old separate binaries that have one pynix command in their place.
_LEGACY: Final = {
    "nix-build": "build",
    "nix-instantiate": "eval` or `pynix derivation show",
    "nix-shell": "develop` or `pynix shell",
}

# Statuses in the table for which pynix does the job.
_HAS: Final = frozenset({"implemented", "untested"})

_ASSIGNMENT: Final = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*=")
_GAP: Final = re.compile(r"\APYNIX_GAP=#?[1-9][0-9]*\Z")

# Programs that run the command after their `--`.
_DASHDASH_RUNNERS: Final = frozenset({"usertee", "systemd-run", "pystemctl"})

_MAX_DEPTH: Final = 3


def pynix_commands(table: Path) -> dict[tuple[str, ...], bool]:
    """Every ``nix`` command, and whether pynix has it."""
    # The table's own shape: command path to its fields.
    raw: dict[str, dict[str, object]] = json.loads(table.read_text())
    return {tuple(name.split()): row["status"] in _HAS for name, row in raw.items()}


def load_parser() -> ModuleType | None:
    """The git-write hook's shell parser, or None when it is not beside this."""
    for name in ("pretooluse-block-git-write.py", "jj-block-git-write"):
        path = _HERE / name
        if not path.exists():
            continue
        loader = importlib.machinery.SourceFileLoader("_git_write_hook", str(path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        if spec is None:
            return None
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module
    return None


def unwrap(argv: list[str], parser: ModuleType) -> list[str]:
    """``argv`` without the assignments and runners in front of the command."""
    while argv:
        head = Path(argv[0]).name
        if _ASSIGNMENT.match(argv[0]):
            argv = argv[1:]
        elif head in _DASHDASH_RUNNERS and "--" in argv:
            argv = argv[argv.index("--") + 1 :]
        elif head == "flock":
            argv = argv[1:]
            while argv and argv[0].startswith("-"):
                argv = argv[1:]
            argv = argv[1:]
        else:
            stripped: list[str] = parser._strip_prefix_runners(argv)
            if len(stripped) == len(argv):
                return argv
            argv = stripped
    return argv


def nix_command(args: list[str], commands: dict[tuple[str, ...], bool]) -> str | None:
    """The command of ``nix ARGS`` that pynix has, or None.

    The first word that starts a known command is taken as the command, so an
    option's value in front of it needs no table of options.
    """
    if "--" in args:
        args = args[: args.index("--")]
    groups = {path[0] for path in commands}
    for index, word in enumerate(args):
        if word not in groups:
            continue
        if (word,) in commands:
            return word if commands[word,] else None
        rest = [arg for arg in args[index + 1 :] if not arg.startswith("-")]
        if rest and commands.get((word, rest[0])):
            return f"{word} {rest[0]}"
        return None
    return None


def lines(text: str, parser: ModuleType) -> list[list[str]]:
    """The words of each command line in ``text``.

    The shared parser reads a newline as a space, which hides the command
    that starts the next line. A line that ends inside a quote is read with
    the lines after it.
    """
    found: list[list[str]] = []
    pending = ""
    for line in text.replace("\\\n", " ").split("\n"):
        pending += line
        tokens: list[str] | None = parser._tokenize(pending)
        if tokens is None:
            pending += "\n"
            continue
        found.append(tokens)
        pending = ""
    return found


def denied(
    command: str,
    parser: ModuleType,
    commands: dict[tuple[str, ...], bool],
    depth: int = 0,
) -> tuple[str, str] | None:
    """What was run and the pynix command for it, or None to allow."""
    if depth > _MAX_DEPTH:
        return None
    text: str = parser._strip_heredoc_bodies(command)
    tokenized = lines(parser._BACKTICK_RE.sub(" ", text), parser)
    if any(_GAP.match(token) for tokens in tokenized for token in tokens):
        return None
    nested: list[str] = [m.group(1) for m in parser._BACKTICK_RE.finditer(text)]
    for raw in (argv for tokens in tokenized for argv in parser._argvs(tokens)):
        argv = unwrap(raw, parser)
        if not argv:
            continue
        head = Path(argv[0]).name
        if head in _LEGACY:
            return head, _LEGACY[head]
        if head == "nix":
            found = nix_command(argv[1:], commands)
            if found is not None:
                return f"nix {found}", found
        if head in parser._SHELL_RUNNERS and "-c" in argv[:-1]:
            nested.append(argv[argv.index("-c") + 1])
    for inner in nested:
        found_inner = denied(inner, parser, commands, depth + 1)
        if found_inner is not None:
            return found_inner
    return None


def refusal(ran: str, instead: str) -> str:
    return (
        f"`{ran}`: use `pynix {instead}`. It has no positional attribute: "
        "`nix build --file . a b` is `pynix build --file . --attr a --attr b`, "
        "`nix build .#a` is `pynix build --flake .#a`, and `nix run --file . a "
        "-- ARGS` is `pynix run --file . --attr a -- ARGS`. The pynix skill has "
        "the full mapping. When pynix lacks the flag or gives a wrong result: "
        "find or file the issue in nixidae/nixidae (label `source: pynix`), "
        "then put `PYNIX_GAP=<issue number>` in front of the nix command and "
        "name the issue in the reply."
    )


def main() -> None:
    hook_input = json.load(sys.stdin)
    if hook_input.get("tool_name") != "Bash" or shutil.which("pynix") is None:
        return
    parser = load_parser()
    if parser is None:
        return
    command = hook_input.get("tool_input", {}).get("command", "")
    found = denied(command, parser, pynix_commands(_COMMANDS))
    if found is None:
        return
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": refusal(*found),
                }
            }
        )
    )


if __name__ == "__main__":
    main()
