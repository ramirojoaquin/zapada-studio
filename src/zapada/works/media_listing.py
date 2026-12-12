"""yt-dlp searches and lists for the new work box: what can be chosen before downloading anything.
Only the search text or the list URL travels to whoever serves it (YouTube or another site); never audio. The
functions that read yt-dlp's output are pure so they can be tested with recorded outputs, without network."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from subprocess import CompletedProcess

from zapada.runtime.processes import console_interpreter
from zapada.works.media_convert import FetchError, run_command

# Every yt-dlp run starts like this: the bundled yt-dlp, never updating itself, and with `--ignore-config` so the
# person's own yt-dlp configuration (`-x`, `--recode-video`, `--exec`...) cannot change what the import gets.
YT_DLP_COMMAND = (console_interpreter(), "-m", "yt_dlp", "--ignore-config", "--no-update")

SEARCH_RESULT_LIMIT = 10
THUMBNAIL_TIMEOUT_SECONDS = 10
THUMBNAIL_MAX_BYTES = 2_000_000
THUMBNAIL_SCHEMES = ("http", "https")
SLUG_SEPARATORS = re.compile(r"[-_]+")

CommandRunner = Callable[[list[str], str], CompletedProcess]


@dataclass(frozen=True)
class ListedEntry:
    """A search result or a song of a list, with what the box shows."""

    url: str
    title: str
    channel: str = ""
    duration: float | None = None
    thumbnail_url: str = ""


@dataclass(frozen=True)
class Listing:
    """What a list URL returns: its title and its songs. `is_playlist` false: the URL was a single work."""

    title: str
    entries: tuple[ListedEntry, ...]
    is_playlist: bool


def title_from_url(url: str) -> str:
    """Fallback title for lists that carry none per song (SoundCloud): the last segment of the URL."""
    slug = urllib.parse.urlsplit(url).path.rstrip("/").rpartition("/")[2]
    return SLUG_SEPARATORS.sub(" ", urllib.parse.unquote(slug)).strip().capitalize()


def pick_thumbnail(entry: dict) -> str:
    """The smallest thumbnail that works for a row: the first of `thumbnails`, or `thumbnail`."""
    thumbnails = entry.get("thumbnails") or []
    if thumbnails and thumbnails[0].get("url"):
        return str(thumbnails[0]["url"])
    return str(entry.get("thumbnail") or "")


def parse_entry(entry: dict) -> ListedEntry | None:
    """A flat yt-dlp entry; None if it carries nowhere to go."""
    url = entry.get("url") or entry.get("webpage_url")
    if not url:
        return None
    duration = float(entry["duration"]) if entry.get("duration") else None
    return ListedEntry(
        url=str(url),
        title=str(entry.get("title") or title_from_url(str(url))),
        channel=str(entry.get("channel") or entry.get("uploader") or ""),
        duration=duration,
        thumbnail_url=pick_thumbnail(entry),
    )


def parse_search_output(stdout: str) -> list[ListedEntry]:
    """The results of `--flat-playlist --dump-json`: one JSON per line."""
    entries = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        entry = parse_entry(json.loads(line))
        if entry is not None:
            entries.append(entry)
    return entries


def parse_listing(text: str) -> Listing:
    """The output of `--flat-playlist --dump-single-json`. A URL that is a single work carries its whole record, without
    `entries`: it stays as a list of one song with `is_playlist` false."""
    document = json.loads(text)
    if document.get("_type") != "playlist":
        entry = parse_entry({**document, "url": document.get("webpage_url") or document.get("original_url")})
        return Listing(str(document.get("title") or ""), (entry,) if entry is not None else (), False)
    entries = [entry for entry in map(parse_entry, document.get("entries") or []) if entry is not None]
    return Listing(str(document.get("title") or ""), tuple(entries), True)


def build_search_command(query: str, limit: int) -> list[str]:
    return [*YT_DLP_COMMAND, "--no-warnings", "--flat-playlist", "--dump-json", f"ytsearch{limit}:{query}"]


def build_listing_command(url: str) -> list[str]:
    """`--yes-playlist`: here the whole list is wanted, unlike in each song's download."""
    return [*YT_DLP_COMMAND, "--no-warnings", "--flat-playlist", "--yes-playlist", "--dump-single-json", url]


def search_videos(query: str, limit: int = SEARCH_RESULT_LIMIT, run: CommandRunner = run_command) -> list[ListedEntry]:
    """Searches YouTube with yt-dlp (`ytsearch`), without account or key and without downloading anything."""
    query = query.strip()
    if not query:
        return []
    return parse_search_output(run(build_search_command(query, limit), "youtube-search").stdout)


def read_listing(url: str, run: CommandRunner = run_command) -> Listing:
    """The songs of a list (YouTube, SoundCloud, Bandcamp...) without downloading anything."""
    return parse_listing(run(build_listing_command(url), "playlist-listing").stdout)


def download_thumbnail_bytes(url: str) -> bytes:
    """A result's thumbnail; only http and https, with maximum time and size."""
    if urllib.parse.urlsplit(url).scheme not in THUMBNAIL_SCHEMES:
        raise FetchError("thumbnail-download-failed", "unsupported-scheme", url=url)
    try:
        with urllib.request.urlopen(url, timeout=THUMBNAIL_TIMEOUT_SECONDS) as response:
            content = response.read(THUMBNAIL_MAX_BYTES + 1)
    except (urllib.error.URLError, OSError) as error:
        raise FetchError("thumbnail-download-failed", str(error), url=url) from error
    if len(content) > THUMBNAIL_MAX_BYTES:
        raise FetchError("thumbnail-download-failed", "too-large", url=url)
    return content
