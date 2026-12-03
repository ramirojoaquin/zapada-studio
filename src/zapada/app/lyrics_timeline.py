"""La letra de la obra (`lyrics.json`, docs/formats.md) lista para los visores de karaoke y de voz (LYR-06, VIS-17):
versos con sílabas que siempre tienen inicio y fin.

`lyrics.json` puede traer tiempos en `null`: una letra por versos (`alignment: verse`) no tiene tiempo por palabra, y
una palabra o un verso pueden quedar sin ninguno. Acá se completan así:

- un verso sin tiempo toma el fin del verso anterior y el inicio del siguiente (o 0 y `UNTIMED_LINE_SECONDS`);
- las sílabas sin tiempo de un tramo se reparten, por cantidad de letras, el lapso entre la sílaba anterior con tiempo
  (o el inicio del verso) y la siguiente (o el fin del verso);
- una sílaba sin fin dura hasta la siguiente, como mucho `FILL_MAX_SECONDS` (la regla de `lyrics.json`).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError

FILL_MAX_SECONDS = 1.5
UNTIMED_LINE_SECONDS = 3.0
MIN_SYLLABLE_SECONDS = 0.05


@dataclass(frozen=True)
class TimedSyllable:
    """Una sílaba con su tiempo. `is_word_start` dice si empieza palabra (lleva un espacio antes, salvo al principio
    del verso); `is_interpolated`, si su tiempo no salió de la alineación."""

    text: str
    start: float
    end: float
    is_word_start: bool
    is_interpolated: bool


@dataclass(frozen=True)
class LyricLine:
    start: float
    end: float
    syllables: tuple[TimedSyllable, ...]

    @property
    def text(self) -> str:
        return "".join((" " if syllable.is_word_start and index else "") + syllable.text
                       for index, syllable in enumerate(self.syllables))


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _raw_syllables(verse: dict) -> list[dict]:
    """Las sílabas del verso con su palabra marcada (las que tienen texto)."""
    syllables = []
    for word in verse.get("words", []):
        for index, syllable in enumerate(word.get("syllables", [])):
            text = str(syllable.get("text", ""))
            if text:
                syllables.append({"text": text, "start": _number(syllable.get("start")),
                                  "end": _number(syllable.get("end")), "is_word_start": index == 0,
                                  "is_interpolated": bool(syllable.get("interpolated")) or syllable.get("start") is None})
    return syllables


def _line_span(verse: dict, syllables: list[dict]) -> tuple[float | None, float | None]:
    starts = [syllable["start"] for syllable in syllables if syllable["start"] is not None]
    ends = [syllable["end"] for syllable in syllables if syllable["end"] is not None]
    start = _number(verse.get("start"))
    end = _number(verse.get("end"))
    start = start if start is not None else (min(starts) if starts else None)
    end = end if end is not None else (max(ends) if ends else None)
    return start, end


def _fill_untimed_runs(syllables: list[dict], line_start: float, line_end: float) -> None:
    """Reparte por letras el lapso de cada tramo de sílabas sin inicio entre sus vecinas con tiempo."""
    index = 0
    while index < len(syllables):
        if syllables[index]["start"] is not None:
            index += 1
            continue
        run_end = index
        while run_end < len(syllables) and syllables[run_end]["start"] is None:
            run_end += 1
        previous = syllables[index - 1] if index else None
        if previous is None:
            span_start = line_start
        else:
            span_start = previous["end"] if previous["end"] is not None else previous["start"]
        span_end = syllables[run_end]["start"] if run_end < len(syllables) else line_end
        span_end = max(span_end, span_start)
        letters = [len(syllable["text"]) for syllable in syllables[index:run_end]]
        total = sum(letters) or 1
        cursor = span_start
        for syllable, count in zip(syllables[index:run_end], letters):
            length = (span_end - span_start) * count / total
            syllable["start"], syllable["end"] = cursor, cursor + length
            cursor += length
        index = run_end


def _close_ends(syllables: list[dict], line_end: float) -> None:
    for index, syllable in enumerate(syllables):
        start = syllable["start"]
        following = syllables[index + 1]["start"] if index + 1 < len(syllables) else None
        end = syllable["end"]
        if end is None or end <= start:
            end = min(following, start + FILL_MAX_SECONDS) if following is not None else max(line_end, start)
        syllable["end"] = max(end, start + MIN_SYLLABLE_SECONDS)


def build_lyric_lines(document: dict) -> list[LyricLine]:
    """Los versos de `lyrics.json` con todos sus tiempos completos, en orden de inicio. Un verso sin sílabas no
    se muestra."""
    verses = document.get("verses")
    if not isinstance(verses, list):
        raise ValueError("lyrics.json no tiene la lista verses")
    raw_lines = []
    for verse in verses:
        if not isinstance(verse, dict):
            raise ValueError("un verso de lyrics.json no es un objeto")
        syllables = _raw_syllables(verse)
        if syllables:
            raw_lines.append((*_line_span(verse, syllables), syllables))
    lines: list[LyricLine] = []
    for index, (start, end, syllables) in enumerate(raw_lines):
        previous_end = lines[-1].end if lines else 0.0
        following = next((line[0] for line in raw_lines[index + 1:] if line[0] is not None), None)
        if start is None:
            start = previous_end
        if end is None or end <= start:
            end = following if following is not None and following > start else start + UNTIMED_LINE_SECONDS
        _fill_untimed_runs(syllables, start, end)
        _close_ends(syllables, end)
        lines.append(LyricLine(start, max(end, syllables[-1]["end"]), tuple(
            TimedSyllable(syllable["text"], syllable["start"], syllable["end"], syllable["is_word_start"],
                          syllable["is_interpolated"]) for syllable in syllables)))
    return sorted(lines, key=lambda line: line.start)


def read_lyric_lines(path: Path) -> list[LyricLine]:
    """La letra de la obra; una lista vacía si todavía no se transcribió."""
    if not path.is_file():
        return []
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("lyrics.json no es un objeto")
        return build_lyric_lines(document)
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise CodedError("lyrics-unreadable", str(error), path=str(path)) from error


def current_line_index(lines: list[LyricLine], seconds: float) -> int:
    """La última línea que ya empezó (-1 antes de la primera)."""
    current = -1
    for index, line in enumerate(lines):
        if line.start <= seconds:
            current = index
        else:
            break
    return current


def syllable_fill(syllable: TimedSyllable, seconds: float) -> float:
    """Cuánto de la sílaba ya se cantó, de 0 a 1 (se pinta hasta su fin, que es la sílaba siguiente o 1,5 s)."""
    if seconds <= syllable.start:
        return 0.0
    if seconds >= syllable.end:
        return 1.0
    return (seconds - syllable.start) / (syllable.end - syllable.start)
