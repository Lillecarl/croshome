from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from playlist_archiver.config import load

if TYPE_CHECKING:
    from pathlib import Path


def test_load_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "cache_dir": "/var/cache/pa",
                "playlists": [{"name": "c", "url": "https://soundcloud.com/x/sets/y", "output_dir": "/m/c"}],
            }
        )
    )
    config = load(path)
    assert config.max_attempts == 3
    assert config.playlists[0].output_template == "%(title)s [%(id)s].%(ext)s"


def test_bad_regex_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "cache_dir": "/c",
                "playlists": [{"name": "c", "url": "u", "output_dir": "/m", "track_pattern": "(unclosed"}],
            }
        )
    )
    with pytest.raises(ValidationError):
        load(path)


def test_unknown_key_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"cache_dir": "/c", "playlists": [], "typo": 1}))
    with pytest.raises(ValidationError):
        load(path)
