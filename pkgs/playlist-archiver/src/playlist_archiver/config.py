"""The configuration file, as the NixOS module writes it."""

from __future__ import annotations

import re
from pathlib import Path  # noqa: TC003 -- pydantic resolves the field types at runtime

from pydantic import BaseModel, ConfigDict, field_validator


class Playlist(BaseModel):
    """One playlist to archive into one directory."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    url: str
    output_dir: Path
    output_template: str = "%(title)s [%(id)s].%(ext)s"
    format: str = "bestaudio"
    max_downloads: int = 20
    title_pattern: str | None = None
    """Only entries whose title matches are archived; the rest are skipped."""
    track_pattern: str | None = None
    """A regex with a group `track` that reads the track number from the title."""
    album: str | None = None
    album_artist: str | None = None

    @field_validator("title_pattern", "track_pattern")
    @classmethod
    def _compiles(cls, value: str | None) -> str | None:
        if value is not None:
            # pydantic reports only ValueError as a validation error; re.error is not one.
            try:
                re.compile(value)
            except re.error as exc:
                raise ValueError(f"not a regex: {exc}") from exc
        return value


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    playlists: list[Playlist]
    cache_dir: Path
    """Where a download is put together before it moves to its output_dir."""
    max_attempts: int = 3
    """A failed entry is tried again on later runs until it has failed this often."""
    sleep_interval: float = 5.0
    max_sleep_interval: float = 20.0


def load(path: Path) -> Config:
    return Config.model_validate_json(path.read_text())
