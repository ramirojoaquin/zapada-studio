"""Búsquedas y listas de yt-dlp para el cuadro de obra nueva (COMP-22 y COMP-23): lo que se puede elegir antes de bajar
nada. Solo viaja el texto de la búsqueda o la URL de la lista a quien la sirve (YouTube u otro sitio); nunca audio
(OTR-11). Las funciones que leen la salida de yt-dlp son puras para probarlas con salidas grabadas, sin red."""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from subprocess import CompletedProcess

from zapada.works.media_convert import FetchError, run_command

SEARCH_RESULT_LIMIT = 10
THUMBNAIL_TIMEOUT_SECONDS = 10
THUMBNAIL_MAX_BYTES = 2_000_000
THUMBNAIL_SCHEMES = ("http", "https")
SLUG_SEPARATORS = re.compile(r"[-_]+")

CommandRunner = Callable[[list[str], str], CompletedProcess]


@dataclass(frozen=True)
class ListedEntry:
    """Un resultado de búsqueda o una canción de una lista, con lo que el cuadro muestra."""

    url: str
    title: str
    channel: str = ""
    duration: float | None = None
    thumbnail_url: str = ""


@dataclass(frozen=True)
class Listing:
    """Lo que devuelve una URL de lista: su título y sus canciones. `is_playlist` falso: la URL era una sola obra."""

    title: str
    entries: tuple[ListedEntry, ...]
    is_playlist: bool


def title_from_url(url: str) -> str:
    """Título de reserva para las listas que no traen uno por canción (SoundCloud): el último tramo de la URL."""
    slug = urllib.parse.urlsplit(url).path.rstrip("/").rpartition("/")[2]
    return SLUG_SEPARATORS.sub(" ", urllib.parse.unquote(slug)).strip().capitalize()


def pick_thumbnail(entry: dict) -> str:
    """La miniatura más chica que sirva para una fila: la primera de `thumbnails`, o `thumbnail`."""
    thumbnails = entry.get("thumbnails") or []
    if thumbnails and thumbnails[0].get("url"):
        return str(thumbnails[0]["url"])
    return str(entry.get("thumbnail") or "")


def parse_entry(entry: dict) -> ListedEntry | None:
    """Una entrada plana de yt-dlp; None si no trae a dónde ir."""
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
    """Los resultados de `--flat-playlist --dump-json`: un JSON por línea."""
    entries = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        entry = parse_entry(json.loads(line))
        if entry is not None:
            entries.append(entry)
    return entries


def parse_listing(text: str) -> Listing:
    """La salida de `--flat-playlist --dump-single-json`. Una URL que es una sola obra trae su ficha entera, sin
    `entries`: queda como lista de una canción con `is_playlist` falso."""
    document = json.loads(text)
    if document.get("_type") != "playlist":
        entry = parse_entry({**document, "url": document.get("webpage_url") or document.get("original_url")})
        return Listing(str(document.get("title") or ""), (entry,) if entry is not None else (), False)
    entries = [entry for entry in map(parse_entry, document.get("entries") or []) if entry is not None]
    return Listing(str(document.get("title") or ""), tuple(entries), True)


def build_search_command(query: str, limit: int) -> list[str]:
    return [sys.executable, "-m", "yt_dlp", "--no-update", "--no-warnings", "--flat-playlist", "--dump-json",
            f"ytsearch{limit}:{query}"]


def build_listing_command(url: str) -> list[str]:
    """`--yes-playlist`: acá sí se quiere la lista entera, al revés que en la descarga de cada canción."""
    return [sys.executable, "-m", "yt_dlp", "--no-update", "--no-warnings", "--flat-playlist", "--yes-playlist",
            "--dump-single-json", url]


def search_videos(query: str, limit: int = SEARCH_RESULT_LIMIT, run: CommandRunner = run_command) -> list[ListedEntry]:
    """Busca en YouTube con yt-dlp (`ytsearch`), sin cuenta ni clave y sin bajar nada."""
    query = query.strip()
    if not query:
        return []
    return parse_search_output(run(build_search_command(query, limit), "youtube-search").stdout)


def read_listing(url: str, run: CommandRunner = run_command) -> Listing:
    """Las canciones de una lista (YouTube, SoundCloud, Bandcamp...) sin bajar nada."""
    return parse_listing(run(build_listing_command(url), "playlist-listing").stdout)


def download_thumbnail_bytes(url: str) -> bytes:
    """La miniatura de un resultado; solo http y https, con tiempo y tamaño máximos."""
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
