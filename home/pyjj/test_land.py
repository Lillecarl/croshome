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
    base = repo.ids("main")[0]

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
    theirs = _remote_moves(repo, bare)
    repo.ok("new", "main", "-m", "work")
    repo.write("work.txt", "w\n")
    repo.ok("new")
    assert repo.run("wf", "land").returncode == 0
    first = repo.ids("main")
    repo.ok("git", "fetch")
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
