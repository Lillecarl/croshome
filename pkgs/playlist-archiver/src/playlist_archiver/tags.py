"""The tags an archived file gets, from the entry's metadata and the playlist."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Playlist


def track_number(title: str, pattern: str | None) -> int | None:
    """The track number in *title*, read by *pattern*'s group `track`."""
    if pattern is None:
        return None
    found = re.search(pattern, title, re.IGNORECASE)
    if found is None:
        return None
    return int(found.group("track"))


def iso_date(upload_date: str | None) -> str | None:
    """yt-dlp's `20261028` as `2026-10-28`, which music players read as a date."""
    if upload_date is None or not re.fullmatch(r"\d{8}", upload_date):
        return None
    return f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}"


def title_selected(title: str, pattern: str | None) -> bool:
    return pattern is None or re.search(pattern, title, re.IGNORECASE) is not None


def meta_fields(title: str, upload_date: str | None, playlist: Playlist) -> dict[str, str]:
    """`meta_*` fields for the info dict; yt-dlp's FFmpegMetadata writes them as tags."""
    fields: dict[str, str] = {}
    if (track := track_number(title, playlist.track_pattern)) is not None:
        fields["meta_track"] = str(track)
    if (date := iso_date(upload_date)) is not None:
        fields["meta_date"] = date
    if playlist.album is not None:
        fields["meta_album"] = playlist.album
    if playlist.album_artist is not None:
        fields["meta_album_artist"] = playlist.album_artist
    return fields
