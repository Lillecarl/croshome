"""Archive each playlist through yt-dlp's library, one entry at a time."""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor.common import PostProcessor
from yt_dlp.utils import YoutubeDLError

from .state import EntryState, RunCounts, wants_attempt
from .tags import meta_fields, title_selected

if TYPE_CHECKING:
    from .config import Config, Playlist
    from .state import State

log = logging.getLogger(__name__)

# yt-dlp's info dicts are untyped dicts with a schema that varies by site.
type Info = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Entry:
    entry_id: str
    url: str


class _YtdlpLog:
    """yt-dlp's logger interface, onto `logging`: its screen output is debug."""

    def __init__(self) -> None:
        self.log = logging.getLogger("yt_dlp")

    def debug(self, msg: str) -> None:
        self.log.debug(msg)

    def info(self, msg: str) -> None:
        self.log.debug(msg)

    def warning(self, msg: str) -> None:
        self.log.warning(msg)

    def error(self, msg: str) -> None:
        self.log.error(msg)


class _Tag(PostProcessor):
    """Set the `meta_*` fields before the download, so FFmpegMetadata writes them."""

    def __init__(self, playlist: Playlist) -> None:
        super().__init__(None)
        self.playlist = playlist

    def run(self, information: Info) -> tuple[list[str], Info]:
        title = information.get("title") or ""
        information.update(meta_fields(title, information.get("upload_date"), self.playlist))
        return [], information


def ytdlp_params(config: Config, playlist: Playlist) -> Info:
    """The options `yt-dlp --embed-metadata --embed-thumbnail` sets, plus pacing."""
    return {
        "format": playlist.format,
        "outtmpl": {"default": playlist.output_template},
        "paths": {"home": str(playlist.output_dir), "temp": str(config.cache_dir / playlist.name)},
        # yt-dlp caches the SoundCloud client id under $HOME, read-only for a service user.
        "cachedir": str(config.cache_dir / "yt-dlp"),
        "writethumbnail": True,
        "postprocessors": [
            {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": False, "add_infojson": None},
            {"key": "EmbedThumbnail", "already_have_thumbnail": False},
        ],
        "overwrites": False,
        "noprogress": True,
        "quiet": True,
        "logger": _YtdlpLog(),
        "sleep_interval_requests": 1,
        "sleep_interval": config.sleep_interval,
        "max_sleep_interval": config.max_sleep_interval,
    }


def list_entries(ydl: YoutubeDL, url: str) -> list[Entry]:
    listing = ydl.extract_info(url, download=False, process=False)
    if listing is None:
        return []
    entries: list[Entry] = []
    for raw in listing.get("entries") or []:
        entry_url = raw.get("url") or raw.get("webpage_url")
        if raw.get("id") and entry_url:
            entries.append(Entry(str(raw["id"]), entry_url))
    return entries


def final_path(info: Info) -> str | None:
    downloads = info.get("requested_downloads") or []
    if downloads and downloads[-1].get("filepath"):
        return downloads[-1]["filepath"]
    return info.get("filepath")


def archive_playlist(config: Config, playlist: Playlist, state: State) -> RunCounts:
    """Archive what *state* does not hold yet, at most `max_downloads` attempts."""
    # A download that failed to reach output_dir left its files here; nothing in
    # it outlives a run, and on a small disk they add up.
    shutil.rmtree(config.cache_dir / playlist.name, ignore_errors=True)
    known = state.known(playlist.name)
    downloaded = failed = skipped = 0

    with YoutubeDL(ytdlp_params(config, playlist)) as ydl:
        ydl.add_post_processor(_Tag(playlist), when="pre_process")
        entries = list_entries(ydl, playlist.url)
        log.info("%s: %d entries listed", playlist.name, len(entries))

        for entry in entries:
            if downloaded + failed >= playlist.max_downloads:
                break
            if not wants_attempt(known.get(entry.entry_id), config.max_attempts):
                continue
            try:
                info = ydl.extract_info(entry.url, download=False)
                if info is None or info.get("_type") in {"playlist", "multi_video"}:
                    state.record(playlist.name, entry.entry_id, entry.url, EntryState.SKIPPED, error="not one entry")
                    skipped += 1
                    continue
                title = info.get("title") or ""
                if not title_selected(title, playlist.title_pattern):
                    state.record(playlist.name, entry.entry_id, entry.url, EntryState.SKIPPED, title=title)
                    skipped += 1
                    continue
                existed = Path(ydl.prepare_filename(info)).exists()
                result = ydl.process_ie_result(info, download=True)
            except (YoutubeDLError, OSError) as exc:
                log.warning("%s: %s failed: %s", playlist.name, entry.url, exc)
                state.record(playlist.name, entry.entry_id, entry.url, EntryState.FAILED, error=str(exc))
                failed += 1
                continue
            state.record(
                playlist.name, entry.entry_id, entry.url, EntryState.DONE, title=title, path=final_path(result)
            )
            if not existed:
                downloaded += 1
                log.info("%s: archived %s", playlist.name, title)

    return RunCounts(downloaded=downloaded, failed=failed, skipped=skipped)


def archive_all(config: Config, state: State) -> dict[str, RunCounts]:
    """Every playlist, one after another, so a site sees one client at a time."""
    results: dict[str, RunCounts] = {}
    for playlist in config.playlists:
        run_id = state.start_run(playlist.name)
        try:
            counts = archive_playlist(config, playlist, state)
        except (YoutubeDLError, OSError) as exc:
            log.error("%s: listing failed: %s", playlist.name, exc)
            counts = RunCounts(failed=1)
        state.finish_run(run_id, counts)
        results[playlist.name] = counts
    return results
