from __future__ import annotations

from pathlib import Path

from playlist_archiver.config import Playlist
from playlist_archiver.tags import iso_date, meta_fields, title_selected, track_number

CLAPCAST = r"^clapcast #(?P<track>\d+)"


def playlist(**overrides: object) -> Playlist:
    return Playlist.model_validate({"name": "p", "url": "https://x", "output_dir": Path("/tmp/x"), **overrides})


def test_track_number_from_title() -> None:
    assert track_number("CLAPCAST #587", CLAPCAST) == 587
    assert track_number("DCR801 - Drumcode Radio Live", r"^DCR(?P<track>\d+)") == 801


def test_track_number_absent() -> None:
    assert track_number("Some guest mix", CLAPCAST) is None
    assert track_number("CLAPCAST #587", None) is None


def test_iso_date() -> None:
    assert iso_date("20261028") == "2026-10-28"
    assert iso_date(None) is None
    assert iso_date("2026") is None


def test_title_selected() -> None:
    assert title_selected("DCR801 - x", r"^DCR\d+")
    assert not title_selected("Adam Beyer presents Drumcode", r"^DCR\d+")
    assert title_selected("anything", None)


def test_meta_fields_full() -> None:
    p = playlist(track_pattern=CLAPCAST, album="CLAPCAST", album_artist="Claptone")
    assert meta_fields("CLAPCAST #587", "20261028", p) == {
        "meta_track": "587",
        "meta_date": "2026-10-28",
        "meta_album": "CLAPCAST",
        "meta_album_artist": "Claptone",
    }


def test_meta_fields_leaves_out_what_is_unknown() -> None:
    assert meta_fields("A guest mix", None, playlist(track_pattern=CLAPCAST)) == {}
