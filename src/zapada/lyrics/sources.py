"""Where the lyrics come from (COMP-16): Whisper by default, and on request LRCLIB, pasted text or a `.lrc` file.

What needs no network or Qt lives here: the source names, reading a `.lrc` and the `lyrics/provided.json` file with
the chosen lyrics, which the engine reads to align them with the audio. It only uses the standard library.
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
# A `.lrc` is a small text; a bigger one is not lyrics.
MAX_LYRICS_BYTES = 1_000_000

TIMESTAMP = re.compile(r"\[(\d+):(\d{1,2}(?:[.:]\d{1,3})?)\]")
OFFSET_TAG = re.compile(r"^\[offset:\s*([+-]?\d+)\s*\]$", re.IGNORECASE)
WORD_TIMESTAMP = re.compile(r"<\d+:\d{1,2}(?:[.:]\d{1,3})?>")


@dataclass(frozen=True)
class ProvidedLine:
    """A verse of the chosen lyrics; `start` is the time it came with (a `.lrc`), None if the text had none."""

    text: str
    start: float | None = None


@dataclass(frozen=True)
class ProvidedLyrics:
    """The lyrics chosen by the user: their source, their verses and, if they came from LRCLIB, the record they came
    from."""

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
    """The timed verses of a `.lrc`: each line can carry several `[mm:ss.xx]` marks; metadata tags (`[ar:...]`) are
    ignored except `[offset:ms]`, which shifts all the times; per-word marks `<mm:ss.xx>` are discarded. A line with a
    mark and no text is not a verse. They come out sorted by time."""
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
    """One verse per non-empty line, without timing."""
    return [ProvidedLine(" ".join(line.split())) for line in text.splitlines() if line.strip()]


def provided_from_text(text: str, source: str, lrclib_id: int | None = None) -> ProvidedLyrics:
    """The lyrics of a text: with time marks it is timed lyrics, without them plain-text lyrics by verses. Without any
    verse it is the error `lyrics-text-empty`."""
    lines = parse_lrc(text) or parse_plain_text(text)
    if not lines:
        raise CodedError("lyrics-text-empty")
    return ProvidedLyrics(source, tuple(lines), lrclib_id)


def read_lrc_file(path: Path) -> ProvidedLyrics:
    """A `.lrc` (or plain text) from disk; `lyrics-file-unreadable` if it cannot be read as text."""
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
