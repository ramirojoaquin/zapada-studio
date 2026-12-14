"""The yt-dlp search of the new work box: the results to choose one from before downloading anything.
Only the search text travels to whoever serves it (YouTube); never audio. The functions that read yt-dlp's output are
pure so they can be tested with recorded outputs, without network."""
from __future__ import annotations

import json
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

CommandRunner = Callable[[list[str], str], CompletedProcess]


@dataclass(frozen=True)
class ListedEntry:
    """A search result, with what the box shows."""

    url: str
    title: str
    channel: str = ""
    duration: float | None = None
    thumbnail_url: str = ""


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
        title=str(entry.get("title") or url),
        channel=str(entry.get("channel") or entry.get("uploader") or ""),
        duration=duration,
        thumbnail_url=pick_thumbnail(entry),
    )


def parse_search_output(stdout: str) -> list[ListedEntry]:
    """The results of a flat search (`--flat-playlist --dump-json`): one JSON per line."""
    entries = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        entry = parse_entry(json.loads(line))
        if entry is not None:
            entries.append(entry)
    return entries


def build_search_command(query: str, limit: int) -> list[str]:
    return [*YT_DLP_COMMAND, "--no-warnings", "--flat-playlist", "--dump-json", f"ytsearch{limit}:{query}"]


def search_videos(query: str, limit: int = SEARCH_RESULT_LIMIT, run: CommandRunner = run_command) -> list[ListedEntry]:
    """Searches YouTube with yt-dlp (`ytsearch`), without account or key and without downloading anything."""
    query = query.strip()
    if not query:
        return []
    return parse_search_output(run(build_search_command(query, limit), "youtube-search").stdout)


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
