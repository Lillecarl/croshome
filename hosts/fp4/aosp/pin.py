#!/usr/bin/env agent-python
"""Pin Android source projects in pins.json, by commit and hash.

``pin.py PROJECT...`` pins projects at the file's AOSP release tag.
``pin.py --lineage DATE PROJECT...`` pins LineageOS's fork of them instead, as
its branch stood at that time. Fetches each new commit once for its hash.

Waydroid's images are LineageOS builds. A project whose code or headers end up
in a module needs LineageOS's fork at the image's build time: AOSP's tag lacks
the later security fixes, and the module would undo them.
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

# Not nix-prefetch-git from PATH: Hydra installs another program by that name.
PREFETCH: Final = (
    *("pynix", "run", "--file", "/etc/nixpkgs", "--attr", "nix-prefetch-git"),
    *("--", "--quiet"),
)
AOSP: Final = "https://android.googlesource.com"
LINEAGE_BRANCH: Final = "lineage-20.0"
PINS: Final = Path(__file__).with_name("pins.json")


@dataclass(frozen=True, slots=True)
class Link:
    src: str
    dest: str


@dataclass(frozen=True, slots=True)
class Pin:
    url: str
    rev: str
    hash: str
    links: list[Link]


def manifest(tag: str) -> dict[str, ET.Element]:
    url = f"{AOSP}/platform/manifest/+/refs/tags/{tag}/default.xml?format=TEXT"
    with urllib.request.urlopen(url, timeout=60) as reply:
        root = ET.fromstring(base64.b64decode(reply.read()))
    return {p.get("path") or p.attrib["name"]: p for p in root.iter("project")}


def commit(url: str, tag: str) -> str:
    ref = f"refs/tags/{tag}"
    out = subprocess.run(
        ["git", "ls-remote", url, ref, f"{ref}^{{}}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    found = {name: rev for rev, name in (line.split("\t") for line in out.splitlines())}
    # An annotated tag's own id is not a commit; the peeled entry is.
    return found.get(f"{ref}^{{}}") or found[ref]


def lineage_commit(repo: str, date: str) -> str:
    query = f"repos/{repo}/commits?sha={LINEAGE_BRANCH}&until={date}&per_page=1"
    return subprocess.run(
        ["gh", "api", query, "--jq", ".[0].sha"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def pin(path: str, project: ET.Element, tag: str, lineage: str | None) -> Pin:
    if lineage:
        repo = f"LineageOS/android_{path.replace('/', '_')}"
        url = f"https://github.com/{repo}"
        rev = lineage_commit(repo, lineage)
    else:
        url = f"{AOSP}/{project.attrib['name']}"
        rev = commit(url, tag)
    print(f"{url} {rev}", file=sys.stderr)
    fetched = subprocess.run(
        [*PREFETCH, "--url", url, "--rev", rev],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout
    links = [
        Link(link.attrib["src"], link.attrib["dest"])
        for link in project.findall("linkfile")
    ]
    return Pin(url, rev, json.loads(fetched)["hash"], links)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("project", nargs="+", help="project path, as in the manifest")
    parser.add_argument(
        "--lineage", metavar="DATE", help="LineageOS's fork, as of this ISO 8601 time"
    )
    args = parser.parse_args()

    pins = json.loads(PINS.read_text())
    tag = pins["tag"]
    wanted = set(args.project)
    known = manifest(tag)
    if missing := wanted - known.keys():
        parser.error(f"not in the manifest of {tag}: {', '.join(sorted(missing))}")

    with ThreadPoolExecutor(4) as pool:
        new = pool.map(
            lambda path: (path, asdict(pin(path, known[path], tag, args.lineage))),
            wanted,
        )
        projects = pins["projects"] | dict(new)
    PINS.write_text(
        json.dumps({"tag": tag, "projects": projects}, indent=1, sort_keys=True) + "\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
