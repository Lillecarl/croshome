"""Cases for ./pretooluse-prefer-pynix.py.

../../../../prefer-pynix.nix runs this at build time on the built hook, which has the
shell parser beside it and the real command table inside it. So a table whose
format moved fails the build.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from typing import Final

# (command, why it is interesting)
ALLOW: Final = [
    ("pynix build --file . --attr a", "the replacement"),
    ("PYNIX_GAP=1825 nix build --keep-failed --file . a", "a named gap"),
    ("PYNIX_GAP=#1825 nix build --file . a", "with the hash sign"),
    ("env PYNIX_GAP=1825 nix build --file . a", "through env"),
    ("cd x && PYNIX_GAP=1825 nix build --file . a", "after a separator"),
    ("nix profile list", "pynix lacks it, and its issue exists"),
    ("nix flake prefetch github:a/b", "a missing command in a group pynix has"),
    ("nix store gc", "partial in pynix"),
    ("nix profile add --file . search", "an argument named as a command"),
    ("git commit -m 'one\nnix build --file . a\ntwo'", "a line in a quoted text"),
    ("nix --version", "no command at all"),
    ("nix daemon --stdio", "omitted on purpose"),
    ("nix-store --query --requisites /nix/store/x", "no single replacement"),
    ("nix-env -p /nix/var/nix/profiles/system --set X", "the documented exception"),
    ("grep -rn 'nix build' docs/", "searching for the words"),
    ("echo nix build", "an argument, not a command"),
    ("cat > a.md <<'EOF'\nnix build --file . a\nEOF", "a heredoc body"),
    ("ssh host nix build --file . a", "another machine"),
    ("cat build.nix", "a file name"),
    ("nixfmt --check a.nix", "another program"),
    ('echo "unbalanced', "cannot be lexed"),
]

# (command, the pynix command the refusal names, why it is interesting)
DENY: Final = [
    ("nix build --file . a", "build", "the plain form"),
    ("nix eval --file . a", "eval", "a second command"),
    ("nix --option cores 4 build --file . a", "build", "options with values first"),
    ("nix flake show", "flake show", "a two-word command"),
    ("nix store ls --json /nix/store/x", "store ls", "with a flag after it"),
    ("nix hash to-base32 x", "hash to-base32", "implemented, untested"),
    ("UMBRELLA_DEV=all nix build --file . a", "build", "behind an assignment"),
    ("PYNIX_GAP= nix build --file . a", "build", "a gap with no number"),
    ("PYNIX_GAP=yes nix build --file . a", "build", "a gap that is no number"),
    ("sudo nix build --file . a", "build", "behind sudo"),
    ("timeout 60 nix build --file . a", "build", "behind timeout"),
    ("flock --close /run/l nix build --file . a", "build", "behind flock"),
    ("usertee --name t -- nix build --file . a", "build", "behind usertee"),
    ("cd x && nix build --file . a 2>&1 | tail -3", "build", "in a pipeline"),
    ("cd x\nnix build --file . a", "build", "on a later line"),
    ("timeout 9 \\\n  nix build --file . a", "build", "on a continued line"),
    ("out=$(nix build --file . a)", "build", "in a substitution"),
    ("out=`nix eval --file . a`", "eval", "in backticks"),
    ("bash -c 'nix build --file . a'", "build", "in a nested shell"),
    ("/run/current-system/sw/bin/nix build --file . a", "build", "by absolute path"),
    ("nix run --file . a -- nix profile list", "run", "arguments after the dashes"),
    ("nix-build -A a", "build", "an old binary"),
]


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <built hook>", file=sys.stderr)
        return 2
    loader = importlib.machinery.SourceFileLoader("prefer_pynix", sys.argv[1])
    spec = importlib.util.spec_from_loader(loader.name, loader)
    if spec is None:
        print("FAIL: no spec for the hook", file=sys.stderr)
        return 1
    hook = importlib.util.module_from_spec(spec)
    loader.exec_module(hook)

    parser = hook.load_parser()
    if parser is None:
        print("FAIL: no shell parser beside the hook", file=sys.stderr)
        return 1
    commands = hook.pynix_commands(hook._COMMANDS)

    cases = [(command, None, why) for command, why in ALLOW] + DENY
    failures = 0
    for command, expected, why in cases:
        found = hook.denied(command, parser, commands)
        got = None if found is None else found[1]
        if got != expected:
            failures += 1
            print(
                f"FAIL: expected {expected}, got {got}: {command!r} [{why}]",
                file=sys.stderr,
            )
    if failures:
        print(f"{failures} of {len(cases)} cases failed", file=sys.stderr)
        return 1
    print(f"all {len(cases)} cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
