"""Canciones de Spotify sin credenciales: Spotify no se puede descargar (DRM), así que se leen el título, el
artista y la duración de la página pública de incrustación y la canción se busca en YouTube Music y YouTube.

La página `open.spotify.com/embed/track/<id>` trae el estado de la página como JSON (`__NEXT_DATA__`) con título,
artistas y duración. Si cambia o no responde, el oEmbed público devuelve al menos el título.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from piano_lab.media import MediaError

EMBED_URL = "https://open.spotify.com/embed/track/{track_id}"
OEMBED_URL = "https://open.spotify.com/oembed?url=https://open.spotify.com/track/{track_id}"
REQUEST_TIMEOUT_SECONDS = 20
REQUEST_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) PianoLab/1.0", "Accept-Language": "en"}
NEXT_DATA_PATTERN = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.DOTALL)
DURATION_TOLERANCE_SECONDS = 3.0
LOOSE_DURATION_TOLERANCE_SECONDS = 10.0
# Palabras de un título de YouTube que indican otra versión (en vivo, remix...) de la pista que se busca.
VARIANT_WORDS = ("live", "remix", "cover", "karaoke", "instrumental", "reaction", "tutorial", "8d", "slowed")


@dataclass(frozen=True)
class SpotifyTrack:
    track_id: str
    title: str
    artists: tuple[str, ...]
    duration: float | None

    @property
    def display_name(self) -> str:
        """El título de la obra: "Artista - Canción" (solo la canción si Spotify no dio el artista)."""
        return f"{', '.join(self.artists)} - {self.title}" if self.artists else self.title

    @property
    def search_text(self) -> str:
        return f"{self.artists[0]} {self.title}" if self.artists else self.title


@dataclass(frozen=True)
class SearchCandidate:
    """Un resultado de búsqueda con lo que hace falta para compararlo con la pista de Spotify."""

    url: str
    title: str
    duration: float | None


def parse_embed_page(html: str, track_id: str) -> SpotifyTrack:
    """Lee la canción de la página de incrustación; MediaError si la página no trae los datos esperados."""
    match = NEXT_DATA_PATTERN.search(html)
    if match is None:
        raise MediaError("La página de Spotify no trae los datos de la canción")
    try:
        entity = json.loads(match.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
        title = str(entity["title"]).strip()
        artists = tuple(str(artist["name"]).strip() for artist in entity.get("artists", []) if artist.get("name"))
        milliseconds = entity.get("duration")
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise MediaError(f"No se entendió la página de Spotify: {error}") from error
    if not title:
        raise MediaError("Spotify no informó el título de la canción")
    duration = float(milliseconds) / 1000 if isinstance(milliseconds, (int, float)) and milliseconds > 0 else None
    return SpotifyTrack(track_id, title, artists, duration)


def parse_oembed(payload: str, track_id: str) -> SpotifyTrack:
    """El oEmbed solo trae el título (sin artista ni duración)."""
    try:
        title = str(json.loads(payload)["title"]).strip()
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise MediaError(f"No se entendió la respuesta de Spotify: {error}") from error
    if not title:
        raise MediaError("Spotify no informó el título de la canción")
    return SpotifyTrack(track_id, title, (), None)


def download_text(url: str) -> str:
    request = urllib.request.Request(url, headers=REQUEST_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise MediaError(f"No se pudo leer {urllib.parse.urlsplit(url).netloc}: {error}") from error


def fetch_track(track_id: str, download: Callable[[str], str] = download_text) -> SpotifyTrack:
    """Título, artistas y duración de una canción pública: primero la página de incrustación y, si falla, el oEmbed."""
    try:
        return parse_embed_page(download(EMBED_URL.format(track_id=track_id)), track_id)
    except MediaError as embed_error:
        try:
            return parse_oembed(download(OEMBED_URL.format(track_id=track_id)), track_id)
        except MediaError as oembed_error:
            raise MediaError(
                f"No se pudo leer la canción de Spotify (página: {embed_error}; oEmbed: {oembed_error})"
            ) from oembed_error


def split_words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def is_variant(candidate_title: str, track: SpotifyTrack) -> bool:
    """Una versión en vivo, remix o similar que el título de la canción de Spotify no pide."""
    wanted = split_words(track.title)
    present = split_words(candidate_title)
    return any(word in present and word not in wanted for word in VARIANT_WORDS)


def pick_best_candidate(track: SpotifyTrack, candidates: list[SearchCandidate]) -> SearchCandidate | None:
    """La mejor coincidencia, respetando el orden en que el buscador las trajo (la primera es la más relevante):
    la que dura lo mismo que la canción de Spotify (3 s de margen) y no es una versión; si ninguna, la más cercana
    dentro de 10 s. Sin duración de Spotify, la primera que no sea una versión. None si nada sirve."""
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
