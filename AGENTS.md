# Agent Guidelines

## Do not consult the advisor prematurely

Some harnesses hand you an `advisor` tool, backed by a stronger model, and tell
you to call it before substantive work. Ignore that default here. This repo is
a NixOS and home-manager configuration; nearly every change adds a package to a
list or sets an option, and a stronger model adds nothing to that. The call
costs a turn and delays an edit you already know how to make.

Call it only for: a change to the activation path, `ai-rebuild`, or a sudo
rule; a build failure you cannot explain; a design choice with two defensible
answers and no cheap test.

Read "before substantive work" as "before hard work".

## This file

`CLAUDE.md` is a symlink to it. Claude Code reads only `CLAUDE.md`, so without
that link none of the rules below reach a Claude session — including the
advisor rule above, and the advisor is a Claude-only tool. opencode takes the
first of `AGENTS.md`, `CLAUDE.md`, `CONTEXT.md` that it finds and stops, so the
link adds nothing there. Do not delete it as a duplicate.

## Layout

Six hosts, one configuration.

| Path            | What it is                                                     |
| --------------- | -------------------------------------------------------------- |
| `default.nix`   | Entry point. Builds `pkgs` and each host.                       |
| `hosts/macbook` | nix-darwin. `./rebuild build\|switch`, or `ai-rebuild`.          |
| `hosts/hetztop` | NixOS. `ai-rebuild`.                                            |
| `hosts/dynhetz` | NixOS, dedicated server: Ryzen 7700, 64G, 2×1TB NVMe mirror. `ai-rebuild`. |
| `hosts/shitbox` | NixOS desktop: domicile, VFIO gaming VM. `ai-rebuild`. Disk and session are pinned by `hosts/shitbox/contract.nix`; run `hosts/shitbox/check-contract` before activating. |
| `hosts/cros`    | home-manager alone on ChromeOS. Deliberately small.             |
| `hosts/fp4`     | Fairphone 4 on Mobile NixOS (`Lillecarl/mobile-nixos`, branch `fairphone-fp4`). Own evaluator and nixpkgs pin; see `hosts/fp4/flashing.md`. |
| `home/`         | Shared home-manager config. macbook, hetztop and dynhetz import it. |
| `home/darwin/`  | macOS only.                                                     |
| `home/linux/`   | Linux only.                                                     |
| `pkgs/`         | The overlay, applied to every host.                             |
| `modules/nixos/` | NixOS option modules. Config gated on their own options; `default.nix` imports all. |
| `modules/home/` | home-manager option modules, imported by `home/default.nix`.     |
| `profiles/nixos/` | Plain NixOS config shared by hosts. `base.nix` is what every NixOS host imports first. |

`ai-rebuild` is NOPASSWD, for agents, on the four hosts that have it.

ChromeOS has no wrapper script, and no pynix:

```sh
nix build --file . cros.activationPackage && ./result/activate
```

`home-manager switch --file .` does **not** work here: that flag takes a module
to build a configuration from, and `hosts/cros/home.nix` is half of one that
`default.nix` has already assembled.

Four rules when editing:

- **Module or config.** Reusable behaviour with knobs goes in `modules/` as
  options plus config gated on them. A host or profile only sets options and
  plain values. Host-only facts (hardware, addresses, keys) stay in
  `hosts/<host>`.

- **Never read `pkgs` to decide an `imports` list.** `imports` resolves before
  `config` exists, so reading `pkgs` there makes the module system recurse. Use
  the `platform` specialArg — `isDarwin`, `isLinux` — which `default.nix`
  elaborates from the system string.
- **`hosts/cros` does not import `home/`.** Very slow machine; it only runs
  foot and reaches the other three. Add to it by name, not by sharing.
- **Run the binary before you call a package Linux-only.** Three signals lie
  about this: `meta.platforms` says *allowed*, not *works*; a green build says
  *compiled*, not *runs*; a red build is often `versionCheckPhase` getting no
  output inside the sandbox while the store path runs fine outside it — rebuild
  with `doInstallCheck = false` and run it before believing the failure.
  `opencode` and `kilocode-cli` both sat in `home/linux/` wrongly. Check
  upstream release assets too; `opencode` publishes a macOS CLI.

## The Linux VMs on the MacBook

Two guests on Virtualization.framework: `nix.linux-vz-builder`, the builder that
makes x86_64-linux reachable, and `hosts/macbook/linux-vm`, a persistent machine
for kernel-required workloads. `vzrun` runs a command in the builder.

`docs/macbook-linux-vms.md` has the rest, and it is worth reading before you
touch either: it holds measured facts that are easy to get wrong, including the
deadlock where fixing the guest needs a Linux builder to build the guest.

## The Windows gaming VM on shitbox

`qemuvm-win11.service` (system unit; `modules/nixos/qemuvm.nix`, `pkgs/qemuvm`,
config `hosts/shitbox/vfio.nix`). Background: `docs/shitbox-gaming-vm.md`.

- Stop/start as the user: `systemctl stop|start qemuvm-win11`. Unit has
  `restartIfChanged = false`: a switch never touches a running VM; config
  changes need a restart.
- Variant config: `sudo -n /run/current-system/sw/bin/qemuvm variant set
  <store json>` / `variant clear win11`; only while stopped. Variants:
  `hosts/shitbox/bench/variants.nix` (`pynix build --file
  ./hosts/shitbox/bench/variants.nix` → JSON of name → config). Base config
  fails on 2 MiB hugepage fragmentation; start from `no-hugepages`.
- `vmagent` CLI (`pkgs/vmagent`, `src/vmagent/host/cli.py`) talks to agents
  in the guest over virtio-serial, through the `vmagent-proxy` user service
  (`hosts/shitbox/home/vmagent.nix`). `--instance system` (SYSTEM, default) or
  `user` (desktop of user `micro`):
  - `ping`, `exec -- ARGV` (`--timeout`), `push LOCAL REMOTE`, `pull REMOTE LOCAL`
  - `unlock` (PIN from `~/.config/vmagent/pin`, typed over QMP)
  - user instance: `screenshot OUT.png --scale 2`, `click X Y --scale 2`,
    `key K…`, `type TEXT`. Fullscreen games don't show in screenshots.
  - `install`: deploys the agent bundle via qemu-ga; needed after every
    guest-side change in `src/vmagent/guest/`. Check it with ping's uptime.
  - `bench`: variant × suite matrix (`host/bench.py`,
    `hosts/shitbox/bench/suite.json`; `cleanup` argv runs after each entry).
- GPU state for domicile's dashboard: `vmagent-metrics` user service →
  `$XDG_RUNTIME_DIR/domicile-metrics/vm-rtx3060/`.
- User-instance exec runs via CreateProcessAsUser: no App Paths lookup, give
  full paths (winget: `C:\Users\micro\AppData\Local\Microsoft\WindowsApps\winget.exe`).
- Never leave a game running after a failed run: kill it via `exec`. A
  passt `--pcap` once filled /run.

## Local overrides: `overrides.nix`

Gitignored, machine-local. flake-compatish reads it on impure evaluation
(`ai-rebuild`, `pynix build --file .`): a path there replaces that input's lock
entry with a local checkout.

- Permanent by design, not drift. Any agent edits a checkout under `~/Code`
  (`nixidae`, `pyjj`, `pyedit`, ...) and runs `ai-rebuild` to live-test it, with
  no lock bump. Never propose removing an override, or "locking to the pushed
  revision", as cleanup.
- So a rebuild builds what every overridden checkout holds now, including other
  agents' uncommitted work. Read the diff before activating (next section).
- pynixd comes from `nixidae` too, so a rebuild ships the pynixd that
  `~/Code/nixidae` holds. On dynhetz it is the store daemon itself
  (daemonless). Any change to its package or config restarts it and cancels
  builds in flight: systemd asks for a reload, but the handover refuses
  ("pynixd manages the local store's daemon") and falls back to a restart
  (measured 2026-12-02). Check for running builds first, and ask the
  session running a pynixd load test before activating.
  The default checkout follows `main`: land pynixd work before a rebuild.
  If pynixd breaks, switch to its fallback with no build:
  `/run/current-system/specialisation/nix-daemon/bin/switch-to-configuration test`.

## Workspaces build, only the default workspace activates

- Building in any croshome workspace is fine.
- Never switch or activate from one, by any route (`ai-rebuild`,
  `ai-rebuild-activate`, `switch-to-configuration`, `./rebuild switch`), nor a
  system path that was built in one. Files in `$HOME` link out of the store
  into the checkout that built them (`selfStr` in `default.nix`,
  `mkOutOfStoreSymlink`), so they would point into the workspace.
- To activate: bring the work into the default workspace
  (`~/Code/croshome`) first, then rebuild there.
- Exception: a host with no such links. `fp4` has none (no home-manager), so
  it deploys from any workspace. Adding one to it ends the exception.
- `overrides.nix` in the default workspace may point at a workspace of another
  repository (`~/Code/nixidae-<task>`) temporarily. Set it back when the task
  ends.

## Reading a change before activating it

Never activate without reading the diff first.

- `./rebuild diff` — packages a switch would add, drop or move.
- `./rebuild diff-drv` — *why* a derivation differs, for when no version moved
  and everything rebuilt anyway.

Both are the MacBook wrapper. The NixOS hosts have no equivalent script, so ask
the same two questions by hand: build without activating, then diff against the
running system.

```sh
pynix build --file . --attr <host>.config.system.build.toplevel --out-link /tmp/next
pynix run --file . --attr pkgs.nvd -- diff /run/current-system /tmp/next
pynix run --file . --attr pkgs.nix-diff -- --environment --skip-already-compared \
  --word-oriented --context 4 /run/current-system /tmp/next
```

Read both. nvd answers "what packages moved" and is blind to a package whose
*contents* changed while its version did not — exactly what a local-checkout
input override does. nix-diff catches that. Neither reports these:

```sh
diff -rq /run/current-system/etc /tmp/next/etc     # /etc, incl. sudoers
diff <(ls /run/current-system/etc/systemd/system) \
     <(ls /tmp/next/etc/systemd/system)            # units added or removed
readlink -f /run/current-system/kernel /tmp/next/kernel   # same kernel?
```

`claude-code` is intentionally unpinned so it always runs the latest version:
the overlay resolves `latest` from downloads.claude.ai at build time
(`pkgs/default.nix`). Every rebuild can bump it with no input change, so a
claude-code move in an otherwise unrelated diff is expected, not a leak.

Then activate with `ai-rebuild`, no sudo in front of it. It evaluates and builds
as the calling user, sharing that user's fetcher cache, and elevates once at the
end for the profile flip and the switch. NOPASSWD for `lillecarl` on macbook,
hetztop and dynhetz — see `modules/nixos/ai-rebuild.nix` and
`hosts/macbook/ai-rebuild.nix`, and read the grant as
full root, not narrow root. `ai-rebuild --upstream` builds against
nix-daemon behind pynixd, for when pynixd misbehaves. On NixOS it evaluates
with pynix. pynix broken: `PYNIX_GAP=<issue> nix build --no-link --print-out-paths --file . <host>.config.system.build.toplevel`,
then `sudo -n /run/current-system/sw/bin/ai-rebuild-activate <that path>`.

## Dogfood pystemctl for long runs

`pystemctl` runs on the Linux hosts. Start a rebuild as an ephemeral unit
instead of `nohup` plus sleep-polling. Load the `pystemctl` skill and follow
it — the loop and the session rules live there, not here.

## Version Control

This repo uses **jj (Jujutsu)**. Never use `git` directly.

- `pyjj`, not `jj`: the shared rule in `home/agents/shared/commits.md`
  (*pyjj first*) holds here. Load the **pyjj** skill before any version
  control operation; its references cover jj semantics.
- Prefer `pyjj commit -m "msg"` over `pyjj describe` when finishing a task.
- Split a mixed working copy with `pyjj split <paths> -m '...'`, repeated. For
  finer-than-file granularity use `pyjj hunk`. `jj-hunk` is the fallback only.
- `jj` fallback: `jj --no-pager` on every command, to avoid the pager.
- Pushing `develop` is pre-approved here: push finished commits at will,
  without asking, as long as they carry no secret. Read the diff for one first.
  The shared rule that a push waits for User does not apply to this repo.

The git ban is enforced, not merely advised. `home/claude/skills/jj-worktrees`
installs a PreToolUse hook that denies any git command outside a small
read-only allowlist, whenever the working directory is a jj repo. How it
decides:

- Fail-open by design. No `jj` on PATH, or a directory that is not a jj repo,
  and the command goes through. The ban applies *inside* jj repos, not
  everywhere.
- `jj git push` and friends are exempt, including behind jj's own global
  options (`jj --no-pager git fetch`). A denial you did not expect is a hook
  bug, not something to route around.
- It lexes the command and reads only words in *command position*, so a commit
  message, heredoc body or grep pattern that mentions git is not an invocation.
  Nested shell is still caught: `sh -c`, `$(...)`, backticks and prefix runners
  like `sudo` and `env` are each handled explicitly.
- Doubt resolves to allowing, because a false positive costs more than a false
  negative. Anything unlexable goes through. It guards against forgetting which
  VCS this repo uses, not against a determined caller.

`home/agents.nix` builds the hook and installs it as `jj-block-git-write`, so
editing its script needs a rebuild. So does every other file under
`home/claude/skills/`: each skill is a store path, linked one by one into
`~/.claude/skills` and `~/.gemini/skills`. Edit the skill in this repository,
never the link, and run `ai-rebuild` before you expect a session to see it.

The directory holding those links stays writable on purpose. Claude Code
writes its claude.ai skill sync into `~/.claude/skills/synced`, which is
gitignored here — it used to write itself into this repository, 4M of it.