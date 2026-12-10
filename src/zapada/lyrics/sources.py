"""De dónde sale la letra (COMP-16): Whisper por omisión, y a pedido LRCLIB, un texto pegado o un archivo `.lrc`.

Acá vive lo que no necesita red ni Qt: los nombres de las fuentes, la lectura de un `.lrc` y el archivo
`lyrics/provided.json` con la letra elegida, que lee el motor para alinearla con el audio. Solo usa la biblioteca
estándar.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_json_atomically

SOURCE_WHISPER = "whisper"
SOURCE_LRCLIB = "lrclib"
SOURCE_PASTED = "pasted"
SOURCE_LRC = "lrc"
PROVIDED_SOURCES = (SOURCE_LRCLIB, SOURCE_PASTED, SOURCE_LRC)
PROVIDED_FORMAT_VERSION = 1
# Un `.lrc` es texto chico; uno más grande no es una letra.
MAX_LYRICS_BYTES = 1_000_000

TIMESTAMP = re.compile(r"\[(\d+):(\d{1,2}(?:[.:]\d{1,3})?)\]")
OFFSET_TAG = re.compile(r"^\[offset:\s*([+-]?\d+)\s*\]$", re.IGNORECASE)
WORD_TIMESTAMP = re.compile(r"<\d+:\d{1,2}(?:[.:]\d{1,3})?>")


@dataclass(frozen=True)
class ProvidedLine:
    """Un verso de la letra elegida; `start` es el tiempo que traía (un `.lrc`), None si el texto no lo tenía."""

    text: str
    start: float | None = None


@dataclass(frozen=True)
class ProvidedLyrics:
    """La letra elegida por el usuario: su fuente, sus versos y, si vino de LRCLIB, el registro de donde salió."""

    source: str
    lines: tuple[ProvidedLine, ...]
    lrclib_id: int | None = None

    @property
    def is_synced(self) -> bool:
        return bool(self.lines) and all(line.start is not None for line in self.lines)

    def to_payload(self) -> dict:
        return {"version": PROVIDED_FORMAT_VERSION, "source": self.source, "lrclib_id": self.lrclib_id,
                "lines": [{"text": line.text, "start": line.start} for line in self.lines]}


def parse_timestamp(minutes: str, seconds: str) -> float:
    return int(minutes) * 60 + float(seconds.replace(":", "."))


def parse_lrc(text: str) -> list[ProvidedLine]:
    """Los versos con tiempo de un `.lrc`: cada línea puede traer varias marcas `[mm:ss.xx]`; las etiquetas de
    metadatos (`[ar:...]`) se ignoran salvo `[offset:ms]`, que corre todos los tiempos; las marcas por palabra
    `<mm:ss.xx>` se descartan. Una línea con marca y sin texto no es un verso. Salen ordenadas por tiempo."""
    offset_seconds = 0.0
    found: list[ProvidedLine] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        offset = OFFSET_TAG.match(stripped)
        if offset:
            offset_seconds = int(offset.group(1)) / 1000
            continue
        stamps = TIMESTAMP.findall(stripped)
        if not stamps:
            continue
        content = WORD_TIMESTAMP.sub("", TIMESTAMP.sub("", stripped)).strip()
        content = " ".join(content.split())
        if content:
            found.extend(ProvidedLine(content, max(0.0, parse_timestamp(*stamp) - offset_seconds)) for stamp in stamps)
    return sorted(found, key=lambda line: line.start or 0.0)


def parse_plain_text(text: str) -> list[ProvidedLine]:
    """Un verso por línea no vacía, sin tiempo."""
    return [ProvidedLine(" ".join(line.split())) for line in text.splitlines() if line.strip()]


def provided_from_text(text: str, source: str, lrclib_id: int | None = None) -> ProvidedLyrics:
    """La letra de un texto: con marcas de tiempo es una letra con tiempo, sin ellas una por versos de texto plano.
    Sin ningún verso es el error `lyrics-text-empty`."""
    lines = parse_lrc(text) or parse_plain_text(text)
    if not lines:
        raise CodedError("lyrics-text-empty")
    return ProvidedLyrics(source, tuple(lines), lrclib_id)


def read_lrc_file(path: Path) -> ProvidedLyrics:
    """Un `.lrc` (o texto plano) del disco; `lyrics-file-unreadable` si no se puede leer como texto."""
    try:
        if path.stat().st_size > MAX_LYRICS_BYTES:
            raise CodedError("lyrics-file-unreadable", path=str(path))
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise CodedError("lyrics-file-unreadable", str(error), path=str(path)) from error
    return provided_from_text(text, SOURCE_LRC)


def write_provided(path: Path, provided: ProvidedLyrics) -> None:
    write_json_atomically(path, provided.to_payload())


def read_provided(path: Path) -> ProvidedLyrics:
    """The chosen lyrics the app left for the engine; `lyrics-provided-missing` if missing, of another version or not
    understood."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["version"] != PROVIDED_FORMAT_VERSION:
            raise ValueError(f"unsupported version {payload['version']!r}")
        lines = tuple(ProvidedLine(str(line["text"]), None if line.get("start") is None else float(line["start"]))
                      for line in payload["lines"])
        source = str(payload["source"])
        lrclib_id = payload.get("lrclib_id")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CodedError("lyrics-provided-missing", str(error), path=str(path)) from error
    if source not in PROVIDED_SOURCES or not lines:
        raise CodedError("lyrics-provided-missing", path=str(path))
    return ProvidedLyrics(source, lines, lrclib_id if isinstance(lrclib_id, int) else None)
