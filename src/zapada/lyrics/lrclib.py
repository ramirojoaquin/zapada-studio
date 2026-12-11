"""Búsqueda de letras en LRCLIB (COMP-16, decisión 20): una sola llamada de red, la que el usuario pide.

La búsqueda lleva solo el título y el artista que el usuario ve y puede cambiar en el diálogo, y el User-Agent que
pide LRCLIB (`Zapada Studio/<versión> (https://zapada.com.ar)`): ni audio, ni identificador, ni ruta. Va de a una
(un candado) y, si el servidor contesta 429, espera lo que diga `Retry-After` antes de pedir de nuevo. La dirección
base se cambia con `ZAPADA_LRCLIB_URL` (pruebas con un servidor falso). Solo usa la biblioteca estándar.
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
    """Un registro de LRCLIB. `duration` en segundos (0 si no lo trae)."""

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
        """La letra con tiempo si la hay, si no la plana."""
        return self.synced_lyrics or self.plain_lyrics

    @property
    def has_lyrics(self) -> bool:
        return bool(self.lyrics_text.strip()) and not self.is_instrumental


def parse_results(payload: object, duration: float | None = None) -> list[LrclibResult]:
    """Los registros de la respuesta, los que traen letra primero y, dentro de cada grupo, los de duración más cercana
    a la de la obra (`duration`). Un elemento que no es un objeto se salta; una respuesta que no es lista es un
    error."""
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
    """Cliente de búsqueda. `opener` y `clock` se reemplazan en las pruebas."""

    def __init__(self, base_url: str | None = None, opener: Callable = urllib.request.urlopen,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.base_url = (base_url or lrclib_url()).rstrip("/")
        self._opener = opener
        self._clock = clock
        self._lock = threading.Lock()
        self._blocked_until = 0.0

    def search(self, title: str, artist: str = "", duration: float | None = None) -> list[LrclibResult]:
        """Busca por título y artista. `lyrics-lrclib-busy` (con los segundos de espera) si el servidor pidió esperar y
        todavía no pasó el tiempo; `lyrics-lrclib-unreachable` si no contesta."""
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
