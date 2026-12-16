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


def test_a_trunk_diverged_from_its_remote_follows_the_remote(
    repo: Repo, tmp_path: Path
) -> None:
    """After a fetch, unpushed local trunk commits and a moved remote
    conflict. land rebases the local side onto the remote, then lands
    (#66)."""
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    repo.ok("git", "remote", "add", "origin", str(bare))
    repo.ok("git", "push", "--bookmark", "main")
    base = repo.ids("main")[0]
    git = ["git", "-C", str(bare)]
    tree = subprocess.run(
        [*git, "rev-parse", f"{base}^{{tree}}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    theirs = subprocess.run(
        [*git, "commit-tree", tree, "-p", base, "-m", "theirs"],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **GIT_ENV},
    ).stdout.strip()
    subprocess.run([*git, "update-ref", "refs/heads/main", theirs], check=True)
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
