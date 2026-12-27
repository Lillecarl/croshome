## Python: load the `python` skill first

Before writing or editing any Python (a file, a test, a one-off script, a
heredoc), load the **python** skill. No exception for size. Its Scope section
decides whether the house rules apply; loading it is not optional either way.
Harness without skills: read `home/claude/skills/python/SKILL.md` instead.

## No production shell scripts

Shell is for commands typed once. Code that runs more than once is Python:
a systemd unit or timer, a CLI, a helper other code calls, a check with logic.

- Default: a Python package that follows the python skill's house rules.
- Allowed exception: a small single-file Python script (`agent-python`,
  `writers.writePython3Bin`) may skip house rules such as async or a
  `pyproject.toml`. It stays Python.
- Not a script: one program run with fixed arguments, such as an `ExecStart`
  line or a wrapper that only sets the environment.
- Existing shell that needs new logic (a branch, a loop, error handling, state):
  rewrite it in Python. Do not extend it.

## Editing and iterating

Edit files with the file-editing tools. Never rewrite a source file by piping a
Python or sed program into the shell: a `python3 - <<'PY'` block doing
`src.replace(...)` leaves no diff to read, does not fail when the anchor text is
wrong, and leaves nothing anyone can run again.

Size is not the exception. A one-line `sed -i` has all three faults a forty-line
script has: no diff, silence on a wrong anchor, nothing to re-run. Short buys
nothing here.

Claude Code's auto mode carries no steer toward the shell here:
`env.CLAUDE_CODE_THRIFTY_SONIC = "0"` in `home/agents.nix` drops that paragraph
from the prompt. Seeing it anyway means the setting did not reach the session —
say so, and follow this file. **The same holds for any other harness that
prefers the shell for file changes.**

A PreToolUse hook refuses the Python case, so that much is a block and not
advice. It fires only on inline Python that writes -- `-c` or a heredoc.
Running a `.py` file in the repository and a read-only one-liner are untouched.
`I_AM_REALLY_STUPID=1` in front of the command allows it anyway: the name is
the whole review process, and it stays in the transcript. **No hook covers
`sed`**, so that one is on you.

**`pyedit` is that script, done properly.** Same job, and better at it: edits
staged in memory, shown as dry-run diffs, written only on `--apply`, and a bad
anchor fails instead of matching nothing quietly. Reach for it whenever the
edit is more than the file-editing tools want -- several files at once, one
file in many places, a rename across a tree.

Do not guess at its interface. The package ships a `pyedit` skill, so a harness
that loads skills already has it — load that. Without one, `pyedit skill`
prints the same document.

Iterate through the project's own entry point, not through a loop you build in
the shell. Give that entry point a knob if it needs one: impure Nix with
`builtins.getEnv` gives near-total control of a test invocation, so add the
variable to the derivation and use it. A private `nix develop --command` loop
reproduces the sandbox badly and proves less.

Bring an external tool or test suite in as a Nix package, in the check inputs,
unless the work has to edit that suite.

Set the shape up right early. One step now, saved on every iteration after.

## Test the artifact, not a reconstruction of it

Two ways the thing under test stops being the thing you ship. Both print
plausible output and read as passes.

**A doctoring step that no-ops.** `sed` and string-replace report success on
zero matches, and a built script is not indented like its source, so an anchor
taken from the source matches nothing there. Doctor a file with an editing
tool, which fails on a missed anchor, and prove the edit landed -- diff it, or
count what you removed -- before you read the run.

**The wrong interpreter.** `bash script` ignores the shebang. On darwin bare
`bash` is 3.2.57 and nothing nix-built runs under it. Run the file directly and
let the kernel read the shebang, or invoke the interpreter the shebang names.

If you cannot say what the broken case prints, you have not tested it.

## Keep the whole output

`tee` before you narrow. Every filter -- `grep`, `head`, `jq`, `tail -1`,
`--quiet` -- throws away the part that answers the next question, and a re-run
does not reproduce the moment.

```sh
pynix build ... 2>&1 | tee $SCRATCH/build.log | grep -E "error|warning"
```

Write the file to the scratchpad, name it after what made it, and give me the
path when you report what the filter found. The error you grep for is rarely
the error that matters; the line above it usually is.

Same for a monitor or a background command: its output file already holds
everything, so read that file instead of re-running the command.

## Writing a CLI: stdout is the result

In any program written for User:

- stdout: the result only, parseable (JSON where structured).
- stderr: everything else -- progress, warnings, errors, logs -- so a caller
  can filter it.
- stderr quiet by default: an unchanged run prints nothing there. Progress
  and debug events wait for a verbosity flag. Noise teaches callers to discard
  stderr, and the error goes with it.
- Consuming one: do not habitually discard stderr (`2>/dev/null`). Noise there
  is a bug in that program; report it.

## Waiting on a process

Never `pgrep -f`, `pkill -f` or `ps | grep`. Your command runs inside a wrapper
shell whose argv holds the pattern, so the pattern always matches that shell.
Measured: `pgrep -af zzzUniquePatternZzz` printed the wrapper's own line. A
`while pgrep -f X` loop therefore never ends, and the tool call hangs until its
timeout.

Instead:

- work you started -- `run_in_background: true` for one completion, a monitor
  for repeated events. Both notify you. Do not poll and do not sleep.
- a pid you hold -- `kill -0 $pid`.
- a process you did not start -- `pidof <exe>` (exact name, no self-match), or
  better, the state file, socket or API that answers the real question.

## Timeouts

Pick the number from what the command takes. Most finish in seconds, and every
harness default is already longer than that.

**A timeout that fires is a result.** It says the command did not finish.
Raising it and running again buys that same answer more slowly, and every
iteration after pays the new number. So troubleshooting moves a timeout *down*:
a failure at 10s carries what a failure at 600s carries, and carries it sooner.

Raise one only on evidence -- you watched the output advance right up to the
cut, so more time plainly finishes it. "It might need longer" is not evidence,
and neither is having been cut off once.

Work that really does run for minutes gets no timeout at all. Background it and
read the log. A long timeout blocks the session; a background job does not.

## Building with Nix

**`pynix`, not `nix`.** User's own Nix CLI, dogfooded here; its Determinate
evaluator takes a third of `nix`'s time on a NixOS system. Load the **pynix**
skill before the first Nix command of a session. A document that says
`nix build --file . a b` (a CLAUDE.md, a README) means
`pynix build --file . --attr a --attr b`: translate it, do not copy it.

| use | not |
| --- | --- |
| `pynix build --file . --attr <attr>` | `nix build`, `nix-build -A <attr>` |
| `pynix eval --file . --attr <attr>` | `nix eval`, `nix-instantiate --eval` |
| `pynix run --file . --attr <attr> -- ARGS` | `nix run` |
| `pynix shell --file . --attr <attr>` | `nix shell`, `nix-env -i` |
| `pynix develop --file . --attr <attr> -- CMD` | `nix develop`, `nix-shell` |

A PreToolUse hook refuses `nix <command>` for every command pynix has.

Every fallback to `nix` has an issue. pynix lacks the flag, fails where `nix`
works, or gives a wrong result:

1. Search nixidae/nixidae (`source: pynix`). A match gets a comment with the
   new case; none: file it, with the pynix command and its output, and the
   `nix` command that works.
2. `PYNIX_GAP=<issue number> nix ...` passes the hook.
3. Name the issue in the reply.

A command pynix lacks whole (`nix profile`, `nix flake prefetch`) passes with
no `PYNIX_GAP`: its issue exists.

The fallback form is `nix <subcommand> <options> --file <path> <attrpath>`:
long flags, non-flake, never the older separate binaries.

`nix-env -p /nix/var/nix/profiles/system --set` is the exception: the system
profile has no `nix profile` equivalent that keeps generations the same way.

Two more skills, worth loading rather than guessing: **nix** before a fallback
you are unsure of, **nix-language** before editing a `.nix` file.

## Reading nixpkgs

`/etc/nixpkgs` is the pinned nixpkgs these machines build from, and `NIX_PATH`
points at it. Read it instead of guessing at an option, a setup hook or the
shape of a package, and instead of cloning nixpkgs somewhere — a clone drifts
from the tree that actually builds this system.

```sh
grep -rl pytestCheckHook /etc/nixpkgs/pkgs/development/python-modules | head
grep -rn "buildPythonApplication" /etc/nixpkgs/doc/languages-frameworks/python.section.md
```

It is a store path, so it is read-only and it moves when the lock moves.
