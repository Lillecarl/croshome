"""The backbone tunnel's private key, made on first start, as an environment file.

NetworkManager's declarative profiles take secrets only through
environment files (``ensureProfiles.environmentFiles``), so the key file
becomes ``BACKBONE_KEY=...`` in a file only root reads.

Usage: backbone-key KEY_FILE ENV_FILE WG
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def wg(tool: str, command: str, given: str | None = None) -> str:
    return subprocess.run(
        [tool, command], input=given, capture_output=True, text=True, check=True
    ).stdout.strip()


def main() -> None:
    key_file, env_file, tool = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    os.umask(0o077)
    if not key_file.exists():
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text(wg(tool, "genkey") + "\n")
    key = key_file.read_text().strip()
    env_file.write_text(f"BACKBONE_KEY={key}\n")
    pub = key_file.with_name(key_file.name + ".pub")
    pub.write_text(wg(tool, "pubkey", key) + "\n")
    pub.chmod(0o644)


if __name__ == "__main__":
    main()
