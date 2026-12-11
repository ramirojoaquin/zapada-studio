"""Lyrics file (Transcripcion/lyrics/lyrics.json): verses, words, syllables and timings. Contract in
docs/formats.md.

It receives the already aligned words (text, start, end, confidence and characters with their time, built by the
WhisperX engine) and decides the syllabification, the time of each syllable and the verses. It only uses the
standard library.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_json_atomically
from zapada.lyrics.sources import SOURCE_WHISPER
from zapada.lyrics.syllables import syllabify_for_language
from zapada.lyrics.verses import split_into_verses

LOGGER = logging.getLogger(__name__)
LYRICS_FORMAT_VERSION = 1
LYRICS_LANGUAGE_KEY = "lyrics_language"
# Word by word with an alignment model, or by verses with Whisper's timings (language without a free model).
ALIGNMENT_WORD = "word"
ALIGNMENT_VERSE = "verse"
# Where the language came from: pinned in obra.json or detected by Whisper.
LANGUAGE_FIXED = "fixed"
LANGUAGE_DETECTED = "detected"
# A syllable is painted until the next one, but at most this long (what the karaoke viewer asks for).
FILL_MAX_SECONDS = 1.5
MIN_FILL_SECONDS = 0.05
# The last syllable of a verse lasts at least this long even if its letters are shorter.
LAST_SYLLABLE_MIN_SECONDS = 0.12


def letter_timed_span(chars: list[dict], start: int, end: int) -> tuple[float | None, float | None]:
    """Start of the first letter with a time and end of the last, within chars[start:end]; None if none has one."""
    timed = [char for char in chars[start:end] if char.get("start") is not None]
    if not timed:
        return None, None
    return timed[0]["start"], timed[-1]["end"]


def interpolate_syllable_times(word: dict, pieces: list[str]) -> list[tuple[float | None, float | None]]:
    """Timings of syllables without letters with their own time: spread over the word's span by letter count."""
    word_start, word_end = word.get("start"), word.get("end")
    if word_start is None or word_end is None:
        return [(None, None) for _ in pieces]
    total = sum(len(piece) for piece in pieces)
    span = word_end - word_start
    times = []
    cursor = 0
    for piece in pieces:
        times.append((round(word_start + span * cursor / total, 3),
                      round(word_start + span * (cursor + len(piece)) / total, 3)))
        cursor += len(piece)
    return times


def build_word_syllables(word: dict, language: str) -> list[dict]:
    """Syllables of a word with their letter timing (without the fill up to the next one, which the verse adds)."""
    text = str(word["text"])
    chars = word.get("chars") or []
    pieces = syllabify_for_language(text, language)
    if "".join(pieces) != text:
        raise ValueError(f"el silabeo de {text!r} no conserva el texto")
    if chars and len(chars) != len(text):
        raise ValueError(f"{len(chars)} letras con tiempo para la palabra {text!r}")
    syllables = []
    position = 0
    for piece in pieces:
        end_position = position + len(piece)
        start, end = letter_timed_span(chars, position, end_position) if chars else (None, None)
        syllables.append({"text": piece, "start": start, "end": end, "interpolated": start is None})
        position = end_position
    if any(syllable["interpolated"] for syllable in syllables):
        times = interpolate_syllable_times(word, pieces)
        for syllable, (start, end) in zip(syllables, times, strict=True):
            if syllable["interpolated"]:
                syllable["start"], syllable["end"] = start, end
    return syllables


def fill_verse_syllables(verse_words: list[dict]) -> None:
    """Up to the start of the next syllable (at most FILL_MAX_SECONDS); the last one of the verse, up to the end of its
    letters."""
    timed = [syllable for word in verse_words for syllable in word["syllables"] if syllable["start"] is not None]
    for index, syllable in enumerate(timed):
        start = syllable["start"]
        if index + 1 < len(timed):
            next_start = timed[index + 1]["start"]
            syllable["end"] = round(min(max(next_start, start + MIN_FILL_SECONDS), start + FILL_MAX_SECONDS), 3)
        else:
            syllable["end"] = round(max(syllable["end"] or start, start + LAST_SYLLABLE_MIN_SECONDS), 3)


def build_word_entry(word: dict, language: str) -> dict:
    return {"text": word["text"], "start": word.get("start"), "end": word.get("end"), "score": word.get("score"),
            "syllables": build_word_syllables(word, language)}


def first_known(values: list[float | None]) -> float | None:
    return next((value for value in values if value is not None), None)


def last_known(values: list[float | None]) -> float | None:
    return next((value for value in reversed(values) if value is not None), None)


@dataclass(frozen=True)
class LyricsHeader:
    """Document header: language (pinned or detected, with its confidence; None if it was pinned), Whisper model and
    duration of the vocal track."""

    language: str
    language_source: str
    language_confidence: float | None
    model: str
    compute_type: str
    duration_seconds: float
    source: str = SOURCE_WHISPER
    lrclib_id: int | None = None

    def to_payload(self, alignment: str, align_model: str | None) -> dict:
        return {
            "version": LYRICS_FORMAT_VERSION, "source": self.source, "lrclib_id": self.lrclib_id, "is_edited": False,
            "language": self.language, "language_source": self.language_source,
            "language_confidence": self.language_confidence, "model": self.model, "compute_type": self.compute_type,
            "duration_seconds": round(self.duration_seconds, 1), "alignment": alignment, "align_model": align_model,
        }


def build_lyrics_document(words: list[dict], header: LyricsHeader, align_model: str) -> dict:
    """Lyrics document aligned per word: verses by phrase and pause, with their words and syllables. `words` carries
    text, start, end, score and chars (each letter with start and end, or None if it was not aligned); `align_model`
    is the alignment model's repository."""
    verses = []
    for verse_words in split_into_verses(words):
        entries = [build_word_entry(word, header.language) for word in verse_words]
        fill_verse_syllables(entries)
        verses.append({"start": first_known([word["start"] for word in entries]),
                       "end": last_known([word["end"] for word in entries]), "words": entries})
    return {**header.to_payload(ALIGNMENT_WORD, align_model), "verses": verses}


def untimed_words(text: str) -> list[dict]:
    """Words of a Whisper text without their own time (without alignment there is no time per word or per letter)."""
    return [{"text": token, "start": None, "end": None, "score": None, "chars": []} for token in text.split()]


def build_segment_verses(segment: dict, language: str) -> list[dict]:
    """Verses of an unaligned Whisper segment: it is cut by phrase and length as usual, and the segment's time is spread
    over its verses by letter count. The words and syllables stay without time."""
    words = untimed_words(str(segment.get("text", "")))
    start, end = segment.get("start"), segment.get("end")
    if not words or start is None or end is None:
        return []
    total = sum(len(word["text"]) for word in words)
    verses = []
    cursor = 0
    for verse_words in split_into_verses(words):
        verse_start = start + (end - start) * cursor / total
        cursor += sum(len(word["text"]) for word in verse_words)
        verses.append({"start": round(verse_start, 3), "end": round(start + (end - start) * cursor / total, 3),
                       "words": [build_word_entry(word, language) for word in verse_words]})
    return verses


def build_verse_lyrics_document(segments: list[dict], header: LyricsHeader) -> dict:
    """Lyrics document by verses, for a language without an alignment model with a free license: Whisper's segments
    (text, start, end) into verses with their time; words and syllables without time."""
    verses = [verse for segment in segments for verse in build_segment_verses(segment, header.language)]
    return {**header.to_payload(ALIGNMENT_VERSE, None), "verses": verses}


def read_lyrics_document(path: Path) -> dict | None:
    """The lyrics file as a dictionary; None if it cannot be read or is not a JSON object (reported in the log)."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        LOGGER.warning("No se pudo leer la letra %s: %s", path, error)
        return None
    if not isinstance(document, dict):
        LOGGER.warning("La letra %s no es un objeto JSON", path)
        return None
    return document


def read_alignment(path: Path) -> str:
    """How the written lyrics were aligned (`word` or `verse`); a file from before this field is per word. An unreadable
    file is taken as per word: the "by verses" notice does not appear."""
    document = read_lyrics_document(path)
    return ALIGNMENT_VERSE if document is not None and document.get("alignment") == ALIGNMENT_VERSE else ALIGNMENT_WORD


REPLACE_EDITED_ARGUMENT = "--replace-edited"


def read_lyrics_source(path: Path) -> str:
    """The source of the written lyrics (`whisper`, `lrclib`, `pasted` or `lrc`); a file without the field, or
    unreadable, is from Whisper."""
    document = read_lyrics_document(path) if path.is_file() else None
    source = document.get("source") if document is not None else None
    return source if isinstance(source, str) and source else SOURCE_WHISPER


def is_lyrics_edited(path: Path) -> bool:
    """Whether the user corrected the written lyrics by hand (`is_edited`): redoing them would overwrite that."""
    document = read_lyrics_document(path) if path.is_file() else None
    return document is not None and document.get("is_edited") is True


def ensure_edited_lyrics_can_be_replaced(path: Path, is_replacing_allowed: bool) -> None:
    """Lyrics corrected by hand are not overwritten unless the caller said so with `--replace-edited` (the app adds it
    after asking the user): `lyrics-edited-protected`."""
    if not is_replacing_allowed and is_lyrics_edited(path):
        raise CodedError("lyrics-edited-protected", path=str(path))


@dataclass(frozen=True)
class LyricsLanguage:
    """The language a lyrics file was made with: code, whether it was pinned or detected, and the detection
    confidence."""

    code: str
    source: str
    confidence: float | None

    def needs_redo(self, fixed_language: str | None) -> bool:
        """Whether the lyrics no longer match the language requested in obra.json: another pinned language, or detection
        requested for lyrics made with a pinned language. Pinning the same language that was detected changes
        nothing."""
        if fixed_language is None:
            return self.source == LANGUAGE_FIXED
        return self.code != fixed_language


def read_lyrics_language(path: Path) -> LyricsLanguage | None:
    """The language of the written lyrics; None if there are no lyrics or they cannot be read."""
    if not path.is_file():
        return None
    document = read_lyrics_document(path)
    if document is None or not isinstance(document.get("language"), str):
        return None
    confidence = document.get("language_confidence")
    return LyricsLanguage(document["language"], str(document.get("language_source") or LANGUAGE_DETECTED),
                          confidence if isinstance(confidence, (int, float)) else None)


def read_fixed_language(work_document: dict) -> str | None:
    """Language pinned in obra.json (key `lyrics_language`, code like "es"); None if there is none, so Whisper detects
    it."""
    value = work_document.get(LYRICS_LANGUAGE_KEY)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise CodedError("lyrics-bad-language", f"{LYRICS_LANGUAGE_KEY}={value!r}")
    return value.strip().lower()


def write_lyrics_document(path: Path, document: dict) -> None:
    """Writes the document to a temporary file and renames it: the presence of the file says the stage finished."""
    write_json_atomically(path, document)
