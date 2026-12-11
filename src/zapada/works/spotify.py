"""Spotify songs without credentials: Spotify cannot be downloaded (DRM), so the title, artist and duration are read
from the public embed page and the song is searched on YouTube Music and YouTube.

The page `open.spotify.com/embed/track/<id>` carries the page state as JSON (`__NEXT_DATA__`) with title, artists and
duration. If it changes or does not respond, the public oEmbed returns at least the title.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from zapada.works.media import MediaError

EMBED_URL = "https://open.spotify.com/embed/track/{track_id}"
OEMBED_URL = "https://open.spotify.com/oembed?url=https://open.spotify.com/track/{track_id}"
REQUEST_TIMEOUT_SECONDS = 20
REQUEST_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Zapada/1.0", "Accept-Language": "en"}
NEXT_DATA_PATTERN = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.DOTALL)
DURATION_TOLERANCE_SECONDS = 3.0
LOOSE_DURATION_TOLERANCE_SECONDS = 10.0
# Words in a YouTube title that indicate another version (live, remix...) of the track being searched.
VARIANT_WORDS = ("live", "remix", "cover", "karaoke", "instrumental", "reaction", "tutorial", "8d", "slowed")


@dataclass(frozen=True)
class SpotifyTrack:
    track_id: str
    title: str
    artists: tuple[str, ...]
    duration: float | None

    @property
    def display_name(self) -> str:
        """The work's title: "Artist - Song" (only the song if Spotify gave no artist)."""
        return f"{', '.join(self.artists)} - {self.title}" if self.artists else self.title

    @property
    def search_text(self) -> str:
        return f"{self.artists[0]} {self.title}" if self.artists else self.title


@dataclass(frozen=True)
class SearchCandidate:
    """A search result with what is needed to compare it with the Spotify track."""

    url: str
    title: str
    duration: float | None


def parse_embed_page(html: str, track_id: str) -> SpotifyTrack:
    """Reads the song from the embed page; MediaError if the page does not carry the expected data."""
    match = NEXT_DATA_PATTERN.search(html)
    if match is None:
        raise MediaError("spotify-page-empty")
    try:
        entity = json.loads(match.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
        title = str(entity["title"]).strip()
        artists = tuple(str(artist["name"]).strip() for artist in entity.get("artists", []) if artist.get("name"))
        milliseconds = entity.get("duration")
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise MediaError("spotify-page-unreadable", str(error)) from error
    if not title:
        raise MediaError("spotify-title-missing")
    duration = float(milliseconds) / 1000 if isinstance(milliseconds, (int, float)) and milliseconds > 0 else None
    return SpotifyTrack(track_id, title, artists, duration)


def parse_oembed(payload: str, track_id: str) -> SpotifyTrack:
    """The oEmbed only carries the title (no artist or duration)."""
    try:
        title = str(json.loads(payload)["title"]).strip()
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise MediaError("spotify-response-unreadable", str(error)) from error
    if not title:
        raise MediaError("spotify-title-missing")
    return SpotifyTrack(track_id, title, (), None)


def download_text(url: str) -> str:
    request = urllib.request.Request(url, headers=REQUEST_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise MediaError("host-unreachable", str(error), host=urllib.parse.urlsplit(url).netloc) from error


def fetch_track(track_id: str, download: Callable[[str], str] = download_text) -> SpotifyTrack:
    """Title, artists and duration of a public song: first the embed page and, if it fails, the oEmbed."""
    try:
        return parse_embed_page(download(EMBED_URL.format(track_id=track_id)), track_id)
    except MediaError as embed_error:
        try:
            return parse_oembed(download(OEMBED_URL.format(track_id=track_id)), track_id)
        except MediaError as oembed_error:
            raise MediaError("spotify-track-unreadable", f"{embed_error}\n{oembed_error}") from oembed_error


def split_words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def is_variant(candidate_title: str, track: SpotifyTrack) -> bool:
    """A live version, remix or similar that the Spotify song's title does not ask for."""
    wanted = split_words(track.title)
    present = split_words(candidate_title)
    return any(word in present and word not in wanted for word in VARIANT_WORDS)


def pick_best_candidate(track: SpotifyTrack, candidates: list[SearchCandidate]) -> SearchCandidate | None:
    """The best match, respecting the order in which the search engine brought them (the first is the most relevant):
    the one that lasts the same as the Spotify song (3 s margin) and is not a version; if none, the closest within 10 s.
    Without a Spotify duration, the first that is not a version. None if nothing works."""
    usable = [candidate for candidate in candidates if not is_variant(candidate.title, track)] or candidates
    if track.duration is None:
        return usable[0] if usable else None
    measured = [candidate for candidate in usable if candidate.duration is not None]
    for candidate in measured:
        if abs(candidate.duration - track.duration) <= DURATION_TOLERANCE_SECONDS:
            return candidate
    closest = min(measured, key=lambda candidate: abs(candidate.duration - track.duration), default=None)
    if closest is not None and abs(closest.duration - track.duration) <= LOOSE_DURATION_TOLERANCE_SECONDS:
        return closest
    return None
