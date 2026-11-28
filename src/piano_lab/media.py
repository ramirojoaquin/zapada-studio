"""Qué es una fuente de obra: clasifica el texto de una URL y decide si un archivo local es video, audio o MIDI.

Sin Qt: lo usan el CLI de fetch y la interfaz (diálogo de obra nueva, arrastrar y soltar).
"""
from __future__ import annotations

import json
import re
import subprocess
from enum import Enum
from pathlib import Path

VIDEO_SUFFIXES = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".mpg", ".mpeg", ".wmv", ".flv", ".ts", ".3gp")
AUDIO_SUFFIXES = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".aiff", ".aif",
                  ".alac", ".ape", ".wv", ".mka", ".ac3", ".amr")
MIDI_SUFFIXES = (".mid", ".midi")
MEDIA_SUFFIXES = VIDEO_SUFFIXES + AUDIO_SUFFIXES + MIDI_SUFFIXES

SPOTIFY_HOSTS = ("open.spotify.com", "play.spotify.com", "spotify.link")
SPOTIFY_ID_PATTERN = r"[A-Za-z0-9]{22}"
SPOTIFY_WEB_PATTERN = re.compile(
    rf"^https?://(?:open|play)\.spotify\.com/(?:intl-[a-z-]+/|embed/)?(?P<kind>[a-z]+)/(?P<id>{SPOTIFY_ID_PATTERN})",
    re.IGNORECASE)
SPOTIFY_URI_PATTERN = re.compile(rf"^spotify:(?P<kind>[a-z]+):(?P<id>{SPOTIFY_ID_PATTERN})$", re.IGNORECASE)
WEB_URL_PATTERN = re.compile(r"^https?://[^\s/]+", re.IGNORECASE)


class MediaKind(Enum):
    """Qué contiene una obra: un video (con o sin notas que caen), solo audio o un MIDI."""

    VIDEO = "video"
    AUDIO = "audio"
    MIDI = "midi"


class UrlKind(Enum):
    WEB = "web"
    SPOTIFY_TRACK = "spotify-track"
    SPOTIFY_COLLECTION = "spotify-collection"
    INVALID = "invalid"


class MediaError(RuntimeError):
    """Falla explícita al reconocer una fuente, con el mensaje listo para el usuario."""


def work_kind(document: dict) -> MediaKind:
    """Qué es la obra (obra.json "kind"); las obras viejas no lo traen y son videos."""
    try:
        return MediaKind(document.get("kind", MediaKind.VIDEO.value))
    except ValueError:
        return MediaKind.VIDEO


def parse_spotify_reference(text: str) -> tuple[str, str] | None:
    """(tipo, id) de un enlace o URI de Spotify (`track`, `album`, `playlist`...); None si el texto no lo es."""
    stripped = text.strip()
    match = SPOTIFY_WEB_PATTERN.match(stripped) or SPOTIFY_URI_PATTERN.match(stripped)
    if match is None:
        return None
    return match.group("kind").lower(), match.group("id")


def classify_url(text: str) -> UrlKind:
    """Qué hacer con el texto de una URL: cualquier sitio que yt-dlp soporte, una canción de Spotify (se busca en
    YouTube porque Spotify no se puede descargar), un álbum, lista o artista de Spotify (no se soportan) o algo que
    no es una URL."""
    stripped = text.strip()
    reference = parse_spotify_reference(stripped)
    if reference is not None:
        return UrlKind.SPOTIFY_TRACK if reference[0] == "track" else UrlKind.SPOTIFY_COLLECTION
    if stripped.lower().startswith("spotify:"):
        return UrlKind.SPOTIFY_COLLECTION
    if WEB_URL_PATTERN.match(stripped):
        host = re.sub(r"^https?://", "", stripped, flags=re.IGNORECASE).split("/")[0].lower()
        return UrlKind.SPOTIFY_COLLECTION if host in SPOTIFY_HOSTS else UrlKind.WEB
    return UrlKind.INVALID


def is_url(text: str) -> bool:
    return classify_url(text) != UrlKind.INVALID


def has_media_suffix(path: str | Path) -> bool:
    return Path(path).suffix.lower() in MEDIA_SUFFIXES


def kind_from_streams(probe: dict) -> MediaKind:
    """Video si tiene una pista de video de verdad (la portada de un mp3 o m4a no cuenta); si no, audio."""
    streams = probe.get("streams", [])
    for stream in streams:
        is_cover = stream.get("disposition", {}).get("attached_pic") == 1
        if stream.get("codec_type") == "video" and not is_cover:
            return MediaKind.VIDEO
    if any(stream.get("codec_type") == "audio" for stream in streams):
        return MediaKind.AUDIO
    raise MediaError("El archivo no tiene pistas de video ni de audio")


def guess_media_kind(source: str, is_url: bool) -> MediaKind:
    """Qué tipo de obra saldrá de lo que se escribió, sin tocar el disco ni la red (para el diálogo de obra nueva):
    una canción de Spotify es audio, un archivo local se reconoce por su extensión y el resto se supone video.
    El tipo definitivo lo decide el fetch."""
    if is_url:
        return MediaKind.AUDIO if classify_url(source) == UrlKind.SPOTIFY_TRACK else MediaKind.VIDEO
    suffix = Path(source.strip()).suffix.lower()
    if suffix in MIDI_SUFFIXES:
        return MediaKind.MIDI
    return MediaKind.AUDIO if suffix in AUDIO_SUFFIXES else MediaKind.VIDEO


def detect_media_kind(path: Path) -> MediaKind:
    """MIDI por la extensión; el resto por ffprobe (con pista de video es video, sin ella es audio)."""
    if path.suffix.lower() in MIDI_SUFFIXES:
        return MediaKind.MIDI
    try:
        completed = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)],
            capture_output=True, text=True, check=False)
    except OSError as error:
        raise MediaError(f"No se pudo ejecutar ffprobe: {error}") from error
    if completed.returncode != 0:
        tail = "\n".join(completed.stderr.strip().splitlines()[-3:])
        raise MediaError(f"{path.name} no es un archivo de video, audio ni MIDI que se pueda leer:\n{tail}")
    return kind_from_streams(json.loads(completed.stdout))
