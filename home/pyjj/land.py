"""pyjj workflow `land`: put this workspace's work on top of trunk, and
move trunk to it.

    pyjj wf land                # the bookmark `trunk()` names, else `main`
    pyjj wf land --onto trunk

What an agent does after each finished piece when several workspaces
share one repository. The rebase picks up what the other workspaces
landed meanwhile, and the bookmark move publishes this one's work to
them. Run it after `pyjj commit`: only commits land. Changes still in
`@` stay uncommitted, move onto trunk with `@`, and are named in the
output. With nothing to land, it only moves `@` onto trunk: how a
workspace catches up.

It fetches trunk from its remote first, so the work lands on what is
published now and the push after it is not refused. A remote it cannot
reach is a warning: the landing goes on with the trunk known here.

Only this workspace's own commits move: the mutable ones in `trunk..@`
that descend from trunk's history. A merge that brings in an unrelated
history (a subtree import) or a branch that lives on a remote keeps
that parent and its history verbatim, so those commits keep their
hashes. Work already on top of trunk is not rewritten at all.

A fetch can leave trunk conflicted: unpushed local commits on one side,
a remote that moved on the other. `land` then rebases the local side
onto the remote side first, as `main` is a forward-moving target, and
lands from there. A local side that is already on a remote is refused.

It refuses, and writes nothing, when

- `@` holds changes and there is no commit to land, or
  `pyjj.land.generate` is set, whose command would commit them,
- a commit to land has no description, is in conflict, or is divergent
  (another visible commit has its change id, so one of them is stale),
- the rebase would rewrite a commit another workspace's `@` builds on,
- the rebase leaves a commit, or the changes in `@`, in conflict.

Generated commits. Some repositories commit a file computed from the
commit under it, such as a lock naming its parent's hash. Rebasing one
is wrong even when it applies cleanly, and two workspaces' copies
conflict. Two repo config keys make `land` regenerate them instead:

    pyjj.land.generated   revset: the commits to drop before the rebase
    pyjj.land.generate    command: run after the rebase, in the
                          workspace root, to commit them again on top

With both set, `land` drops the generated commits from the stack,
rebases the rest, runs the command, then moves trunk. The bookmark
moves in a second operation, so a failing command leaves the work
rebased and trunk where it was; running `land` again starts over.
A trunk that follows its remote drops its unpushed generated commits
the same way, and the command writes them again on the rebased trunk.

A default workspace marked read-only (`pyjj.read-only`) mirrors trunk:
`land` moves it there, since nothing else can. Not when it holds changes
of its own; `land` says so and the landing stands.

Landings in one repository are serialised by a lock file in the shared
repo directory, so two workspaces landing at once take turns instead of
leaving trunk conflicted. Trunk only moves forward. Only the local
bookmark moves; pushing stays a separate step. A landed commit is shared
from then on: the next push of trunk, from any workspace, publishes it.
"""

from __future__ import annotations

import contextlib
import fcntl
import importlib.util
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pyjj

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterator

# Another workspace may land between the rebase and the bookmark move
# only from outside the lock (a second clone, a hand-moved bookmark).
ATTEMPTS = 3

MIRROR = "default"


class Land(pyjj.Workflow):
    name = "land"
    help = "Rebase this workspace's work onto trunk, then move trunk to it"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--onto",
            metavar="BOOKMARK",
            help="The trunk bookmark to rebase onto and move (default: the one "
            "the `trunk()` alias names, such as develop@origin, else main)",
        )

    def run(self, repo: pyjj.Repo, args: argparse.Namespace) -> int:
        generated = repo.settings.get_string("pyjj.land.generated")
        generate = repo.settings.get_string("pyjj.land.generate")
        if bool(generated) != bool(generate):
            return _fail(
                "Set both pyjj.land.generated and pyjj.land.generate, or neither."
            )
        onto = args.onto or _trunk(repo)
        with _serialised(Path(repo.workspace.repo_path)):
            _fetch(repo, onto)
            result = _land(repo, onto, generated, generate)
            if result == 0:
                _move_mirror(repo, onto)
                _report_unpushed(repo, onto)
            return result


def _trunk(repo: pyjj.Repo) -> str:
    # This file is read live, while an open session keeps the pyjj it
    # started with, which may not have the function.
    named = getattr(pyjj.fast_forward, "trunk_bookmark", None)
    return (named and named(repo.settings)) or "main"


def _fetch(repo: pyjj.Repo, onto: str) -> None:
    """Take in what the remotes of trunk hold now."""
    remotes = [
        ref.remote
        for ref in repo.remote_bookmarks.values()
        if ref.name == onto and ref.remote != "git" and ref.tracked
    ]
    for remote in remotes:
        try:
            repo.fetch(remote, bookmarks=[onto])
        except (pyjj.JjError, pyjj.PyjjError) as e:
            print(
                f"Warning: Cannot fetch {onto} from {remote}; landing on the "
                f"{onto} known here. {e}",
                file=sys.stderr,
            )


def _report_unpushed(repo: pyjj.Repo, onto: str) -> None:
    """Say that the landed commits are shared, while a push is still due."""
    remote = pyjj.Revset(f"remote_bookmarks(exact:{pyjj.quote(onto)})")
    if not repo.revs(remote):
        return
    waiting = repo.revs(pyjj.bookmark(onto).ancestors() - remote.ancestors()).list()
    if waiting:
        print(
            f"{onto} holds {_count(waiting)} not pushed yet. A push of {onto} from "
            "any workspace publishes them: change them with a new commit on top, "
            "not a rewrite.",
            file=sys.stderr,
        )


def _land(
    repo: pyjj.Repo, onto: str, generated: str | None, generate: str | None
) -> int:
    followed = _follow_remote(repo, onto, generated or "none()")
    if isinstance(followed, int):
        return followed
    if not generated or not generate:
        return _land_plain(repo, onto)
    for _ in range(ATTEMPTS):
        result = _land_generated(repo, onto, generated, generate, followed.regenerate)
        if result is not None:
            return result
    return _fail(f"{onto} kept moving; run land again.")


def _move_mirror(repo: pyjj.Repo, onto: str) -> None:
    """Move a read-only default workspace onto trunk."""
    # This file is read live, while an open session keeps the pyjj it
    # started with. One without `lifecycle` has no read-only workspaces.
    if importlib.util.find_spec("pyjj.lifecycle") is None:
        return
    mirror = repo.reload().workspaces.get(MIRROR)
    if mirror is None or mirror.root is None or not mirror.root.is_dir():
        return
    if not pyjj.lifecycle.is_read_only(pyjj.lifecycle.settings_at(str(mirror.root))):
        return
    trunk = repo.bookmarks[onto].target
    if [parent.id for parent in mirror.target.parents] == [trunk.id]:
        return
    try:
        repo.move_workspace(MIRROR, onto)
    except pyjj.workspaces.MoveRefused as e:
        print(f"Warning: {e}", file=sys.stderr)
    else:
        print(f"Moved the {MIRROR} workspace to {onto}.", file=sys.stderr)


def _land_plain(repo: pyjj.Repo, onto: str) -> int:
    plan = _plan(repo, onto, None)
    if isinstance(plan, int):
        return plan
    stack, rewrites = plan
    if not stack and not rewrites:
        print(f"Nothing to land: @ is already on {onto}.")
        return 0
    try:
        with repo.transaction(f"land onto {onto}") as tx:
            if rewrites:
                _rebase(tx, onto)
            if stack:
                tx.bookmarks[onto] = "@-"
    except pyjj.ConflictError as e:
        return _conflict(onto, e)
    if not stack:
        print(f"Nothing to land; @ is now on {onto}.")
    else:
        print(
            f"Landed {_count(stack)}; {onto} is now at {_short(repo.bookmarks[onto].target)}."
        )
        _report_uncommitted(repo)
    return 0


def _report_uncommitted(repo: pyjj.Repo) -> None:
    """Name what did not land, for a caller who forgot to commit it."""
    paths = [change.path for change in repo.working_copy.diff()]
    if paths:
        more = f" and {len(paths) - 5} more" if len(paths) > 5 else ""
        print(
            f"Not landed, still uncommitted in @: {', '.join(paths[:5])}{more}",
            file=sys.stderr,
        )


def _land_generated(
    repo: pyjj.Repo, onto: str, generated: str, generate: str, regenerate: bool
) -> int | None:
    """One pass. None: trunk moved while the command ran; go again.
    `regenerate`: run the command even with nothing else to land, since
    following the remote dropped trunk's own generated commits (#88)."""
    trunk = pyjj.bookmark(onto)
    plan = _plan(repo, onto, generated)
    if isinstance(plan, int):
        return plan
    _stack, rewrites = plan
    stale = repo.revs(_own(trunk, "@-")) & generated
    if not regenerate and not repo.revs(_own(trunk, "@-")) - generated:
        # Nothing of this workspace's own: the command would only
        # re-pin trunk's own generated commit (#58).
        return _catch_up(repo, onto, stale, rewrites)
    if rewrites or stale:
        try:
            with repo.transaction(f"land onto {onto}: rebase") as tx:
                if stale:
                    tx.abandon(stale)
                _rebase(tx, onto)
        except pyjj.ConflictError as e:
            return _conflict(onto, e)
    done = subprocess.run(
        shlex.split(generate), cwd=repo.root, stdout=sys.stderr, check=False
    )
    if done.returncode != 0:
        return _fail(
            f"`{generate}` exited {done.returncode}. Your work is rebased "
            f"onto {onto}, and {onto} has not moved. Fix it and land again."
        )
    repo.reload().snapshot()
    if not repo.working_copy.is_empty:
        return _fail(f"`{generate}` left changes in @; commit or drop them, then land.")
    if repo.revs(trunk) - repo.revs("@-").ancestors():
        return None
    stack = repo.revs(_own(trunk, "@-")).list()
    if not stack:
        print(f"Nothing to land; @ is on {onto}.")
        return 0
    with repo.transaction(f"land onto {onto}") as tx:
        tx.bookmarks[onto] = "@-"
    print(
        f"Landed {_count(stack)}; {onto} is now at {_short(repo.bookmarks[onto].target)}."
    )
    return 0


def _catch_up(repo: pyjj.Repo, onto: str, stale: pyjj.Revset, rewrites: bool) -> int:
    """Move `@` onto trunk, dropping generated commits left over from an
    earlier land. Trunk stays where it is."""
    if rewrites or stale:
        try:
            with repo.transaction(f"land onto {onto}: catch up") as tx:
                if stale:
                    tx.abandon(stale)
                _rebase(tx, onto)
        except pyjj.ConflictError as e:
            return _conflict(onto, e)
    print(f"Nothing to land; @ is now on {onto}.")
    return 0


def _plan(
    repo: pyjj.Repo, onto: str, command_for: str | None
) -> tuple[list[pyjj.Commit], bool] | int:
    """The commits to land and whether the stack must move, or an exit code.
    `command_for` is the revset of commits a command generates again."""
    generated = command_for or "none()"
    trunk = pyjj.bookmark(onto)
    repo.snapshot()
    if onto not in repo.bookmarks:
        return _fail(f"No such bookmark: {onto}")
    work = repo.revs(_own(trunk, "@-"))
    if not repo.working_copy.is_empty:
        if command_for is not None:
            return _fail(
                "The working copy has changes, and the command in pyjj.land.generate "
                "would commit them. Commit them first (`pyjj commit -m ...`), then land."
            )
        if not work:
            return _fail(
                "The working copy has changes and there is no commit to land. Commit "
                "them first (`pyjj commit -m ...`), then land. To only catch up: "
                f"`pyjj rebase -b @ -d {shlex.quote(onto)}`."
            )
    if repo.revs(trunk & "conflicts()"):
        return _fail(f"{onto} itself is conflicted; resolve it first.")
    for commit in work - generated:
        if not commit.description.strip():
            return _fail(
                f"Commit {_short(commit)} has no description; "
                "describe it before landing."
            )
    if conflicted := repo.revs((work - generated) & "conflicts()").list():
        return _fail(
            f"Commit {_short(conflicted[0])} has conflicts; resolve them before landing."
        )
    if divergent := repo.revs((work - generated) & "divergent()").list():
        change = divergent[0].change_id
        return _fail(
            f"Commit {_short(divergent[0])} is divergent: another visible commit has "
            f"its change id. Compare them with `pyjj log -r 'change_id({change})'`, "
            "abandon the stale one, then land."
        )
    # Work already on top of trunk moves nothing, even where a merged
    # branch forked from an older trunk.
    on_top = bool(repo.revs(trunk & pyjj.Revset("@-").ancestors()))
    rewrites = not on_top or bool(work & generated)
    # A rewrite under another workspace's `@` leaves it stale, and its
    # unsaved edits end up in a divergent orphan.
    shared = work & pyjj.Revset("working_copies() ~ @").ancestors()
    if rewrites and shared:
        return _fail(
            f"Commit {_short(shared.list()[0])} "
            "is under another workspace's working copy; rebasing it would "
            "leave that workspace stale."
        )
    return work.list(), rewrites


def _own(trunk: pyjj.Revset, head: str) -> pyjj.Revset:
    """This workspace's commits up to `head`: those in `trunk..head` that
    descend from trunk's history. A history that only shares the root
    with trunk (a subtree import) is someone else's, and so is an
    immutable one (a merged branch that lives on a remote) (#37)."""
    based = (pyjj.Revset(head).ancestors() & trunk.ancestors()) - "root()"
    return (pyjj.Revset(head).since(trunk) & based.descendants()) - "immutable()"


def _rebase(tx: pyjj.Transaction, onto: str) -> None:
    """`jj rebase -b @ -d trunk` for this workspace's own commits only,
    asked of the block: an abandon earlier in it rewrote the roots. A
    root that is a merge keeps its parents outside trunk's history."""
    trunk = pyjj.bookmark(onto)
    roots = tx.revs(_own(trunk, "@")).roots().list()
    on_trunk = tx.revs(trunk.ancestors())
    for change_id in [root.change_id for root in roots]:
        root = tx[change_id]
        kept = [parent for parent in root.parents if parent not in on_trunk]
        tx.rebase(source=change_id, onto=[trunk, *kept])


@dataclass(frozen=True, slots=True)
class Followed:
    regenerate: bool = False


def _follow_remote(repo: pyjj.Repo, onto: str, generated: str) -> Followed | int:
    """Resolve a trunk a fetch left conflicted: rebase its unpushed local
    side onto the remote side (#66), or an exit code.

    Generated commits on the local side are dropped, not rebased: they
    name commits that the rebase replaces, and that never reached the
    remote (#88)."""
    bookmark = repo.bookmarks.get(onto)
    if bookmark is None or len(bookmark.targets) < 2:
        return Followed()
    remote = pyjj.Revset(f"remote_bookmarks(exact:{pyjj.quote(onto)})")
    remote_tips = repo.revs(remote).list()
    if len(remote_tips) != 1:
        return _fail(
            f"{onto} is conflicted and has no single remote side; resolve it first."
        )
    local = pyjj.bookmark(onto).ancestors() - remote.ancestors()
    published = repo.revs(local & pyjj.Revset("remote_bookmarks()").ancestors())
    if published:
        return _fail(
            f"{onto} is conflicted and its local side holds pushed commit "
            f"{_short(published.list()[0])}; resolve it first."
        )
    if len(repo.revs(local.heads()).list()) != 1:
        return _fail(
            f"{onto} is conflicted with several local heads; resolve it first."
        )
    stale = repo.revs(local & generated)
    heads = (repo.revs(local) - generated).heads().list()
    if len(heads) > 1:
        return _fail(
            f"{onto} is conflicted with several local heads; resolve it first."
        )
    # The abandon and the rebase rewrite commit ids; change ids survive.
    kept = [commit.change_id for commit in repo.revs(local) - generated]
    remote_tip = remote_tips[0].id
    dropped = bool(stale)
    try:
        with repo.transaction(f"land onto {onto}: follow {onto}@remote") as tx:
            if stale:
                tx.abandon(stale)
            if kept:
                mine = pyjj.Revset(" | ".join(str(c) for c in kept))
                for root in tx.revs(mine).roots().list():
                    tx.rebase(source=root.change_id, onto=remote)
            tx.bookmarks[onto] = heads[0].change_id if heads else remote_tip
    except pyjj.ConflictError as e:
        return _conflict(onto, e)
    print(f"Rebased {onto}'s unpushed commits onto the remote {onto}.", file=sys.stderr)
    return Followed(regenerate=dropped and bool(kept))


@contextlib.contextmanager
def _serialised(repo_path: Path) -> Iterator[None]:
    with (repo_path / "land.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Waiting for another land in this repository...", file=sys.stderr)
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _conflict(onto: str, error: pyjj.ConflictError) -> int:
    return _fail(
        f"Your work conflicts with {onto}: {', '.join(error.change_ids)} would "
        "be conflicted. Nothing was written. Rebase it yourself with "
        f"`pyjj rebase -b @ -d {shlex.quote(onto)}`, resolve the conflicts, then land."
    )


def _count(stack: list[pyjj.Commit]) -> str:
    return f"{len(stack)} commit{'' if len(stack) == 1 else 's'}"


def _short(commit: pyjj.Commit) -> str:
    return f"{commit.change_id.short(12)} {commit.subject}".rstrip()


def _fail(message: str) -> int:
    print(f"Error: {message}", file=sys.stderr)
    return 1
