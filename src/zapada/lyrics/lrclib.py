"""Lyrics search on LRCLIB (COMP-16, decision 20): a single network call, the one the user asks for.

The search carries only the title and artist the user sees and can change in the dialog, and the User-Agent LRCLIB
asks for (`Zapada Studio/<version> (https://zapada.com.ar)`): no audio, no identifier, no path. It goes one at a
time (a lock) and, if the server answers 429, it waits as long as `Retry-After` says before asking again. The base
address is changed with `ZAPADA_LRCLIB_URL` (tests with a fake server). It only uses the standard library.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from zapada.errors import CodedError
from zapada.project import read_version

DEFAULT_URL = "https://lrclib.net"
URL_VARIABLE = "ZAPADA_LRCLIB_URL"
SITE_URL = "https://zapada.com.ar"
TIMEOUT_SECONDS = 15
DEFAULT_RETRY_SECONDS = 60
MAX_RESULTS = 20


def lrclib_url() -> str:
    return (os.environ.get(URL_VARIABLE) or DEFAULT_URL).rstrip("/")


def user_agent() -> str:
    return f"Zapada Studio/{read_version()} ({SITE_URL})"


@dataclass(frozen=True)
class LrclibResult:
    """An LRCLIB record. `duration` in seconds (0 if it has none)."""

    lrclib_id: int
    title: str
    artist: str
    album: str
    duration: float
    is_instrumental: bool
    plain_lyrics: str
    synced_lyrics: str

    @property
    def lyrics_text(self) -> str:
        """The timed lyrics if there are any, otherwise the plain ones."""
        return self.synced_lyrics or self.plain_lyrics

    @property
    def has_lyrics(self) -> bool:
        return bool(self.lyrics_text.strip()) and not self.is_instrumental


def parse_results(payload: object, duration: float | None = None) -> list[LrclibResult]:
    """The records of the response, those with lyrics first and, within each group, those whose duration is closest to
    the work's (`duration`). An element that is not an object is skipped; a response that is not a list is an error."""
    if not isinstance(payload, list):
        raise CodedError("lyrics-lrclib-bad-response")
    results = []
    for entry in payload[:MAX_RESULTS]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), int):
            continue
        results.append(LrclibResult(
            lrclib_id=entry["id"], title=str(entry.get("trackName") or entry.get("name") or ""),
            artist=str(entry.get("artistName") or ""), album=str(entry.get("albumName") or ""),
            duration=float(entry.get("duration") or 0.0), is_instrumental=bool(entry.get("instrumental")),
            plain_lyrics=str(entry.get("plainLyrics") or ""), synced_lyrics=str(entry.get("syncedLyrics") or "")))

    def distance(result: LrclibResult) -> float:
        return abs(result.duration - duration) if duration and result.duration else float("inf")

    return sorted(results, key=lambda result: (not result.has_lyrics, distance(result)))


def parse_retry_after(value: str | None) -> int:
    try:
        return max(1, int(float(value))) if value else DEFAULT_RETRY_SECONDS
    except ValueError:
        return DEFAULT_RETRY_SECONDS


class LrclibClient:
    """Search client. `opener` and `clock` are replaced in tests."""

    def __init__(self, base_url: str | None = None, opener: Callable = urllib.request.urlopen,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.base_url = (base_url or lrclib_url()).rstrip("/")
        self._opener = opener
        self._clock = clock
        self._lock = threading.Lock()
        self._blocked_until = 0.0

    def search(self, title: str, artist: str = "", duration: float | None = None) -> list[LrclibResult]:
        """Searches by title and artist. `lyrics-lrclib-busy` (with the seconds to wait) if the server asked to wait
        and the time has not passed yet; `lyrics-lrclib-unreachable` if it does not answer."""
        if not title.strip():
            return []
        query = {"track_name": title.strip()}
        if artist.strip():
            query["artist_name"] = artist.strip()
        request = urllib.request.Request(f"{self.base_url}/api/search?{urllib.parse.urlencode(query)}",
                                         headers={"User-Agent": user_agent(), "Accept": "application/json"})
        with self._lock:
            remaining = self._blocked_until - self._clock()
            if remaining > 0:
                raise CodedError("lyrics-lrclib-busy", seconds=int(remaining) + 1)
            try:
                with self._opener(request, timeout=TIMEOUT_SECONDS) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                if error.code == 429:
                    seconds = parse_retry_after(error.headers.get("Retry-After") if error.headers else None)
                    self._blocked_until = self._clock() + seconds
                    raise CodedError("lyrics-lrclib-busy", seconds=seconds) from error
                raise CodedError("lyrics-lrclib-unreachable", str(error), url=self.base_url) from error
            except (urllib.error.URLError, OSError, ValueError) as error:
                raise CodedError("lyrics-lrclib-unreachable", str(error), url=self.base_url) from error
        return parse_results(payload, duration)
