"""`pyjj wf land`, driven through the pyjj CLI in scratch repositories.

Run: `agent-python -m pytest home/pyjj/test_land.py`. `PYJJ` names the
pyjj binary (default: `pyjj` on PATH); `LAND_PY` the workflow file
(default: the land.py beside this file).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

LAND = Path(os.environ.get("LAND_PY") or Path(__file__).with_name("land.py"))
PYJJ = os.environ.get("PYJJ") or shutil.which("pyjj") or "pyjj"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "other",
    "GIT_AUTHOR_EMAIL": "other@example.com",
    "GIT_COMMITTER_NAME": "other",
    "GIT_COMMITTER_EMAIL": "other@example.com",
}


class Repo:
    def __init__(self, root: Path, home: Path) -> None:
        self.root = root
        self.env = {
            **os.environ,
            "JJ_USER": "tester",
            "JJ_EMAIL": "tester@example.com",
            "NO_COLOR": "1",
            "XDG_CONFIG_HOME": str(home),
        }
        (home / "jj").mkdir(parents=True)
        (home / "jj" / "config.toml").write_text(f'[pyjj]\nextensions = ["{LAND}"]\n')

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [PYJJ, "-R", str(self.root), *args],
            capture_output=True,
            text=True,
            env=self.env,
            cwd=self.root,
            check=False,
        )

    def ok(self, *args: str) -> str:
        result = self.run(*args)
        assert result.returncode == 0, result.stderr
        return result.stdout

    def ids(self, revset: str) -> list[str]:
        out = self.ok("log", "-r", revset, "--no-graph", "-T", "{{ commit_id }}\n")
        return out.split()

    def write(self, name: str, text: str) -> None:
        (self.root / name).write_text(text)


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    root = tmp_path / "repo"
    root.mkdir()
    r = Repo(root, tmp_path / "home")
    r.ok("git", "init")
    r.write("base.txt", "base\n")
    r.ok("commit", "-m", "base")
    r.ok("bookmark", "create", "main", "-r", "@-")
    return r


def test_a_merged_import_keeps_its_history(repo: Repo) -> None:
    """A merge that imports an unrelated history lands with that history
    untouched; only the workspace's own commits move onto trunk (#37)."""
    repo.ok("new", "root()", "-m", "import one")
    repo.write("imported.txt", "one\n")
    repo.ok("new", "-m", "import two")
    repo.write("imported.txt", "two\n")
    imported = repo.ids("::@ ~ ::main")
    repo.ok("new", "main", "-m", "own")
    repo.write("own.txt", "own\n")
    repo.ok("new", "@", imported[0], "-m", "merge the import")
    repo.ok("new", "main", "-m", "someone else landed")
    repo.write("other.txt", "other\n")
    repo.ok("bookmark", "set", "main", "-r", "@")
    merge = 'description(substring:"merge the import")'
    repo.ok("new", merge)
    result = repo.run("wf", "land")
    assert result.returncode == 0, result.stderr
    assert "Landed 2 commits" in result.stdout
    assert len(repo.ids(f"({imported[0]} | {imported[1]}) & ::main")) == 2
    assert repo.ids("main") == repo.ids(merge)
    own = repo.ids('description(exact:"own\n")')
    assert sorted(repo.ids(f"{merge}-")) == sorted([imported[0], *own])
    assert repo.ids(f"{own[0]}-") == repo.ids('description(substring:"someone else")')


def publish(repo: Repo, tmp_path: Path) -> Path:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    repo.ok("git", "remote", "add", "origin", str(bare))
    repo.ok("git", "push", "--bookmark", "main")
    return bare


def _remote_moves(repo: Repo, bare: Path) -> str:
    """Someone else pushes one empty commit onto the published main."""
    base = repo.ids("main@origin")[0]

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(bare), *args],
            check=True,
            capture_output=True,
            text=True,
            env={**os.environ, **GIT_ENV},
        ).stdout.strip()

    tree = git("rev-parse", f"{base}^{{tree}}")
    theirs = git("commit-tree", tree, "-p", base, "-m", "theirs")
    git("update-ref", "refs/heads/main", theirs)
    return theirs


def test_a_merged_pushed_branch_keeps_its_commits(repo: Repo, tmp_path: Path) -> None:
    """A merge of a branch that lives on a remote lands as is: those
    commits are immutable, and not this workspace's to move (#37)."""
    publish(repo, tmp_path)
    repo.ok("new", "main", "-m", "branch")
    repo.write("branch.txt", "b\n")
    repo.ok("bookmark", "create", "topic", "-r", "@")
    repo.ok("git", "push", "--bookmark", "topic")
    repo.ok("bookmark", "untrack", "topic@origin")
    branch = repo.ids("topic@origin")
    repo.ok("new", "main", "-m", "someone else landed")
    repo.write("other.txt", "o\n")
    repo.ok("bookmark", "set", "main", "-r", "@")
    repo.ok("new", "main", "-m", "own")
    repo.write("own.txt", "own\n")
    repo.ok("new", "@", "topic@origin", "-m", "merge the branch")
    repo.ok("new")
    merge = repo.ids("@-")
    result = repo.run("wf", "land")
    assert result.returncode == 0, result.stderr
    assert "Landed 2 commits" in result.stdout
    assert repo.ids("main") == merge

    # and when trunk moves, only the workspace's own commits are rebased
    repo.ok("new", "main-", "-m", "more")
    repo.write("more.txt", "m\n")
    repo.ok("new", "@", "topic@origin", "-m", "merge again")
    repo.ok("new")
    result = repo.run("wf", "land")
    assert result.returncode == 0, result.stderr
    assert repo.ids("topic@origin") == branch
    assert repo.ids(f"{branch[0]} & ::main") == branch


def test_following_the_remote_writes_generated_commits_again(
    repo: Repo, tmp_path: Path
) -> None:
    """A generated commit names its parent. When trunk follows a remote
    that moved, the unpushed one is dropped and generated anew (#88)."""
    bare = publish(repo, tmp_path)
    script = tmp_path / "generate"
    script.write_text(
        "#!/bin/sh\nset -e\n"
        "git rev-parse HEAD > lock.txt\n"
        f"{PYJJ} commit -m 'generated lock'\n"
    )
    script.chmod(0o755)
    config = Path(repo.env["XDG_CONFIG_HOME"]) / "jj" / "config.toml"
    config.write_text(
        config.read_text()
        + "land.generated = 'description(substring:\"generated lock\")'\n"
        + f"land.generate = '{script}'\n"
    )
    repo.ok("new", "main", "-m", "work")
    repo.write("work.txt", "w\n")
    repo.ok("new")
    assert repo.run("wf", "land").returncode == 0
    first = repo.ids("main")
    theirs = _remote_moves(repo, bare)
    result = repo.run("wf", "land")
    assert result.returncode == 0, result.stderr
    assert repo.ids(f"{theirs} & ::main") == [theirs]
    assert repo.ids("main") != first
    assert len(repo.ids('::main & description(substring:"generated lock")')) == 1
    lock = repo.ok("file", "show", "-r", "main", "lock.txt").strip()
    assert [lock] == repo.ids("main-")
    assert not repo.ok("bookmark", "list", "--conflicted").strip()


def test_a_trunk_diverged_from_its_remote_follows_the_remote(
    repo: Repo, tmp_path: Path
) -> None:
    """After a fetch, unpushed local trunk commits and a moved remote
    conflict. land rebases the local side onto the remote, then lands
    (#66)."""
    theirs = _remote_moves(repo, publish(repo, tmp_path))
    repo.ok("new", "main", "-m", "unpushed")
    repo.write("unpushed.txt", "u\n")
    repo.ok("bookmark", "set", "main", "-r", "@")
    repo.ok("new", "-m", "work")
    repo.write("work.txt", "w\n")
    repo.ok("new")
    repo.ok("git", "fetch")
    assert "main" in repo.ok("bookmark", "list", "--conflicted")
    result = repo.run("wf", "land")
    assert result.returncode == 0, result.stderr
    assert repo.ids("main") == repo.ids("description(substring:work)")
    assert repo.ids("main@origin") == [theirs]
    assert repo.ids(f"{theirs} & ::main") == [theirs]
    assert not repo.ok("bookmark", "list", "--conflicted").strip()


def second(repo: Repo) -> Repo:
    """Another workspace of `repo`, with a finished commit to land."""
    root = repo.root.parent / "second"
    repo.ok("workspace", "add", str(root))
    other = Repo.__new__(Repo)
    other.root, other.env = root, repo.env
    other.ok("new", "main")
    other.write("second.txt", "second\n")
    other.ok("commit", "-m", "from second")
    return other


def test_a_read_only_default_workspace_follows_trunk(repo: Repo) -> None:
    other = second(repo)
    repo.ok("config", "set", "--workspace", "pyjj.read-only", "true")
    landed = other.run("wf", "land")
    assert landed.returncode == 0, landed.stderr
    assert "Moved the default workspace to main." in landed.stderr
    assert (repo.root / "second.txt").read_text() == "second\n"
    assert repo.ids("default@-") == repo.ids("main")


def test_a_read_only_default_workspace_with_changes_stays(repo: Repo) -> None:
    other = second(repo)
    repo.ok("config", "set", "--workspace", "pyjj.read-only", "true")
    repo.write("base.txt", "edited by hand\n")
    landed = other.run("wf", "land")
    assert landed.returncode == 0, landed.stderr
    assert "Warning: " in landed.stderr
    assert (repo.root / "base.txt").read_text() == "edited by hand\n"
    assert other.ids("main") == other.ids("@-")


def test_a_writable_default_workspace_is_left_alone(repo: Repo) -> None:
    other = second(repo)
    before = repo.ids("default@")
    other.ok("wf", "land")
    assert other.ids("default@") == before


def work(repo: Repo, name: str = "work") -> None:
    repo.ok("new", "main", "-m", name)
    repo.write(f"{name}.txt", f"{name}\n")
    repo.ok("new")


def test_land_fetches_trunk_first(repo: Repo, tmp_path: Path) -> None:
    """The remote moved and nobody fetched: the work lands on top of it,
    so the push after the landing goes through."""
    theirs = _remote_moves(repo, publish(repo, tmp_path))
    work(repo)
    result = repo.run("wf", "land")
    assert result.returncode == 0, result.stderr
    assert repo.ids("main-") == [theirs]
    repo.ok("git", "push", "--bookmark", "main")
    assert repo.ids("main@origin") == repo.ids("main")


def test_an_unreachable_remote_is_a_warning(repo: Repo, tmp_path: Path) -> None:
    publish(repo, tmp_path).rename(tmp_path / "gone.git")
    work(repo)
    result = repo.run("wf", "land")
    assert result.returncode == 0, result.stderr
    assert "Warning: Cannot fetch main from origin" in result.stderr
    assert "Landed 1 commit" in result.stdout


def test_land_says_that_unpushed_commits_are_shared(repo: Repo, tmp_path: Path) -> None:
    publish(repo, tmp_path)
    work(repo)
    assert "main holds 1 commit not pushed yet." in repo.run("wf", "land").stderr
    repo.ok("git", "push", "--bookmark", "main")
    assert "not pushed yet" not in repo.run("wf", "land").stderr


def test_an_unpublished_trunk_says_nothing_about_a_push(repo: Repo) -> None:
    work(repo)
    assert "not pushed yet" not in repo.run("wf", "land").stderr


def test_a_divergent_commit_does_not_land(repo: Repo) -> None:
    """Two rewrites of one change from the same operation: both stay
    visible, and landing one would publish a change that has two answers."""
    work(repo)
    before = repo.ok(
        "op", "log", "--no-graph", "--limit", "1", "-T", "{{ id }}"
    ).strip()
    repo.ok("describe", "@-", "-m", "one answer")
    repo.ok("--at-op", before, "describe", "@-", "-m", "another answer")
    repo.ok("status")
    trunk = repo.ids("main")
    result = repo.run("wf", "land")
    assert result.returncode == 1
    assert "is divergent" in result.stderr
    assert repo.ids("main") == trunk


def test_a_conflicted_commit_does_not_land(repo: Repo) -> None:
    """Work already on top of trunk moves nothing, so no rebase would
    report its conflict."""
    for side in ("left", "right"):
        repo.ok("new", "main", "-m", side)
        repo.write("base.txt", f"{side}\n")
    repo.ok(
        "new",
        'description(substring:"left")',
        'description(substring:"right")',
        "-m",
        "merge",
    )
    repo.ok("new")
    trunk = repo.ids("main")
    result = repo.run("wf", "land")
    assert result.returncode == 1
    assert "has conflicts; resolve them before landing" in result.stderr
    assert repo.ids("main") == trunk


def test_uncommitted_changes_move_along_and_do_not_land(repo: Repo) -> None:
    """A file kept uncommitted on purpose stays so across a landing."""
    work(repo)
    repo.ok("new", "main", "-m", "someone else landed")
    repo.write("other.txt", "other\n")
    repo.ok("bookmark", "set", "main", "-r", "@")
    repo.ok("new", 'description(substring:"work")')
    repo.write("kept.txt", "later\n")
    result = repo.run("wf", "land")
    assert result.returncode == 0, result.stderr
    assert "Landed 1 commit" in result.stdout
    assert "Not landed, still uncommitted in @: kept.txt" in result.stderr
    assert (repo.root / "kept.txt").read_text() == "later\n"
    assert (repo.root / "other.txt").exists()
    assert repo.ids("@-") == repo.ids("main")
    assert "kept.txt" not in repo.ok("file", "list", "-r", "main")
    assert "kept.txt" in repo.ok("diff", "--summary")


def test_uncommitted_changes_that_conflict_refuse_the_landing(repo: Repo) -> None:
    work(repo)
    repo.ok("new", "main", "-m", "someone else landed")
    repo.write("base.txt", "theirs\n")
    repo.ok("bookmark", "set", "main", "-r", "@")
    repo.ok("new", 'description(substring:"work")')
    repo.write("base.txt", "mine\n")
    trunk = repo.ids("main")
    result = repo.run("wf", "land")
    assert result.returncode == 1
    assert "Nothing was written" in result.stderr
    assert repo.ids("main") == trunk
    assert (repo.root / "base.txt").read_text() == "mine\n"


def test_only_uncommitted_changes_is_nothing_to_land(repo: Repo) -> None:
    repo.write("forgotten.txt", "x\n")
    result = repo.run("wf", "land")
    assert result.returncode == 1
    assert "there is no commit to land" in result.stderr


def test_a_generate_command_still_needs_a_clean_working_copy(repo: Repo) -> None:
    repo.ok("config", "set", "--repo", "pyjj.land.generated", "none()")
    repo.ok("config", "set", "--repo", "pyjj.land.generate", "touch made")
    work(repo)
    repo.write("kept.txt", "later\n")
    result = repo.run("wf", "land")
    assert result.returncode == 1
    assert "The working copy has changes" in result.stderr


def test_trunk_is_the_bookmark_the_alias_names(repo: Repo, tmp_path: Path) -> None:
    repo.ok("bookmark", "create", "develop", "-r", "main")
    publish(repo, tmp_path)
    repo.ok("git", "push", "--bookmark", "develop")
    repo.ok("config", "set", "--repo", 'revset-aliases."trunk()"', "develop@origin")
    main = repo.ids("main")
    work(repo)
    result = repo.run("wf", "land")
    assert result.returncode == 0, result.stderr
    assert "develop is now at" in result.stdout
    assert repo.ids("develop") == repo.ids("@-")
    assert repo.ids("main") == main
    repo.ok("new", "main")
    assert "on main" in repo.ok("wf", "land", "--onto", "main")
