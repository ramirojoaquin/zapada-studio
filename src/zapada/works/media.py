"""What a work source is: classifies the text of a URL and decides whether a local file is video, audio, MIDI or score.

Without Qt: the fetch CLI and the interface (new work dialog, drag and drop) use it.
"""
from __future__ import annotations

import json
import re
import subprocess
import urllib.parse
from enum import Enum
from pathlib import Path

from zapada.errors import CodedError, tail_lines
from zapada.runtime.processes import hidden_window_options

VIDEO_SUFFIXES = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".mpg", ".mpeg", ".wmv", ".flv", ".ts", ".3gp")
AUDIO_SUFFIXES = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".aiff", ".aif",
                  ".alac", ".ape", ".wv", ".mka", ".ac3", ".amr")
MIDI_SUFFIXES = (".mid", ".midi")
# Scanned or printed scores: they are recognized with Audiveris (optical recognition).
SCORE_OPTICAL_SUFFIXES = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")
# Digital notation: it already carries the notes, converted without recognition (MuseScore or music21).
SCORE_NOTATION_SUFFIXES = (".musicxml", ".xml", ".mxl", ".mscz", ".mscx", ".mei", ".abc", ".krn")
SCORE_SUFFIXES = SCORE_OPTICAL_SUFFIXES + SCORE_NOTATION_SUFFIXES
MEDIA_SUFFIXES = VIDEO_SUFFIXES + AUDIO_SUFFIXES + MIDI_SUFFIXES + SCORE_SUFFIXES

SPOTIFY_HOSTS = ("open.spotify.com", "play.spotify.com", "spotify.link")
SPOTIFY_ID_PATTERN = r"[A-Za-z0-9]{22}"
SPOTIFY_WEB_PATTERN = re.compile(
    rf"^https?://(?:open|play)\.spotify\.com/(?:intl-[a-z-]+/|embed/)?(?P<kind>[a-z]+)/(?P<id>{SPOTIFY_ID_PATTERN})",
    re.IGNORECASE)
SPOTIFY_URI_PATTERN = re.compile(rf"^spotify:(?P<kind>[a-z]+):(?P<id>{SPOTIFY_ID_PATTERN})$", re.IGNORECASE)
WEB_URL_PATTERN = re.compile(r"^https?://[^\s/]+", re.IGNORECASE)
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")


class MediaKind(Enum):
    """What a work contains: a video (with or without notes that fall), audio only, a MIDI or a score."""

    VIDEO = "video"
    AUDIO = "audio"
    MIDI = "midi"
    SCORE = "score"


class UrlKind(Enum):
    WEB = "web"
    SPOTIFY_TRACK = "spotify-track"
    COLLECTION = "collection"
    INVALID = "invalid"


class MediaError(CodedError):
    """Explicit failure when recognizing a source, with its code (the app builds the message)."""


def work_kind(document: dict) -> MediaKind:
    """What the work is (work.json "kind"); a work without it is a video."""
    try:
        return MediaKind(document.get("kind", MediaKind.VIDEO.value))
    except ValueError:
        return MediaKind.VIDEO


def parse_spotify_reference(text: str) -> tuple[str, str] | None:
    """(kind, id) of a Spotify link or URI (`track`, `album`, `playlist`...); None if the text is not one."""
    stripped = text.strip()
    match = SPOTIFY_WEB_PATTERN.match(stripped) or SPOTIFY_URI_PATTERN.match(stripped)
    if match is None:
        return None
    return match.group("kind").lower(), match.group("id")


def is_youtube_url(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == name or host.endswith("." + name) for name in YOUTUBE_HOSTS)


def is_youtube_playlist_url(url: str) -> bool:
    """A YouTube link that names a list and no single video (`/playlist?list=...`). A video link that also carries a
    `list` parameter (`watch?v=...&list=...`, `youtu.be/id?list=...`) is a single video: only that video is imported."""
    if not is_youtube_url(url):
        return False
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(parts.query)
    is_short_link = (parts.hostname or "").lower().endswith("youtu.be") and bool(parts.path.strip("/"))
    return "list" in query and "v" not in query and not is_short_link


def classify_url(text: str) -> UrlKind:
    """What to do with a URL's text: any site yt-dlp supports, a Spotify song (searched on YouTube because Spotify
    cannot be downloaded), a Spotify album, playlist or artist or a YouTube playlist (several songs, not supported) or
    something that is not a URL."""
    stripped = text.strip()
    reference = parse_spotify_reference(stripped)
    if reference is not None:
        return UrlKind.SPOTIFY_TRACK if reference[0] == "track" else UrlKind.COLLECTION
    if stripped.lower().startswith("spotify:"):
        return UrlKind.COLLECTION
    if WEB_URL_PATTERN.match(stripped):
        host = re.sub(r"^https?://", "", stripped, flags=re.IGNORECASE).split("/")[0].lower()
        if host in SPOTIFY_HOSTS or is_youtube_playlist_url(stripped):
            return UrlKind.COLLECTION
        return UrlKind.WEB
    return UrlKind.INVALID


def is_url(text: str) -> bool:
    return classify_url(text) != UrlKind.INVALID


def is_optical_score(path: str | Path) -> bool:
    """True if the score is an image or a PDF (optical recognition); False if it is digital notation."""
    return Path(path).suffix.lower() in SCORE_OPTICAL_SUFFIXES


def has_media_suffix(path: str | Path) -> bool:
    return Path(path).suffix.lower() in MEDIA_SUFFIXES


def kind_from_streams(probe: dict) -> MediaKind:
    """Video if it has a real video track (the cover art of an mp3 or m4a does not count); otherwise, audio."""
    streams = probe.get("streams", [])
    for stream in streams:
        is_cover = stream.get("disposition", {}).get("attached_pic") == 1
        if stream.get("codec_type") == "video" and not is_cover:
            return MediaKind.VIDEO
    if any(stream.get("codec_type") == "audio" for stream in streams):
        return MediaKind.AUDIO
    raise MediaError("no-streams")


def guess_media_kind(source: str, is_url: bool) -> MediaKind:
    """What kind of work will come out of what was typed, without touching disk or network (for the new work dialog): a
    Spotify song is audio, a local file is recognized by its extension and the rest is assumed to be video. The final
    kind is decided by fetch."""
    if is_url:
        return MediaKind.AUDIO if classify_url(source) == UrlKind.SPOTIFY_TRACK else MediaKind.VIDEO
    suffix = Path(source.strip()).suffix.lower()
    if suffix in MIDI_SUFFIXES:
        return MediaKind.MIDI
    if suffix in SCORE_SUFFIXES:
        return MediaKind.SCORE
    return MediaKind.AUDIO if suffix in AUDIO_SUFFIXES else MediaKind.VIDEO


def detect_media_kind(path: Path) -> MediaKind:
    """MIDI and score by extension; the rest by ffprobe (with a video track it is video, without one it is audio)."""
    if path.suffix.lower() in MIDI_SUFFIXES:
        return MediaKind.MIDI
    if path.suffix.lower() in SCORE_SUFFIXES:
        return MediaKind.SCORE
    try:
        completed = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)],
            capture_output=True, text=True, check=False, **hidden_window_options())
    except OSError as error:
        raise MediaError("command-not-run", str(error), tool="ffprobe") from error
    if completed.returncode != 0:
        raise MediaError("unreadable-media", tail_lines(completed.stderr, 3), name=path.name)
    return kind_from_streams(json.loads(completed.stdout))
