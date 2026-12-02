"""Archivo de letra (Transcripcion/lyrics/lyrics.json): versos, palabras, sílabas y tiempos. Contrato en docs/formats.md.

Recibe las palabras ya alineadas (texto, inicio, fin, confianza y caracteres con su tiempo, que arma el motor de
WhisperX) y decide el silabeo, el tiempo de cada sílaba y los versos. Solo usa la biblioteca estándar.
"""
from __future__ import annotations

import json
from pathlib import Path

from zapada.errors import CodedError
from zapada.lyrics.syllables import syllabify_for_language
from zapada.lyrics.verses import split_into_verses

LYRICS_FORMAT_VERSION = 1
LYRICS_LANGUAGE_KEY = "lyrics_language"
# Una sílaba se pinta hasta la siguiente, pero como mucho este tiempo (lo que pide el visor de karaoke).
FILL_MAX_SECONDS = 1.5
MIN_FILL_SECONDS = 0.05
# La última sílaba de un verso dura al menos esto aunque sus letras sean más cortas.
LAST_SYLLABLE_MIN_SECONDS = 0.12


def letter_timed_span(chars: list[dict], start: int, end: int) -> tuple[float | None, float | None]:
    """Inicio de la primera letra con tiempo y fin de la última, dentro de chars[start:end]; None si ninguna tiene."""
    timed = [char for char in chars[start:end] if char.get("start") is not None]
    if not timed:
        return None, None
    return timed[0]["start"], timed[-1]["end"]


def interpolate_syllable_times(word: dict, pieces: list[str]) -> list[tuple[float | None, float | None]]:
    """Tiempos de sílabas sin letras con tiempo propio: se reparten en el span de la palabra por cantidad de letras."""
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
    """Sílabas de una palabra con su tiempo de letras (sin el relleno hasta la siguiente, que pone el verso)."""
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
        for syllable, (start, end) in zip(syllables, times):
            if syllable["interpolated"]:
                syllable["start"], syllable["end"] = start, end
    return syllables


def fill_verse_syllables(verse_words: list[dict]) -> None:
    """Hasta el inicio de la sílaba siguiente (máximo FILL_MAX_SECONDS); la última del verso, hasta el fin de sus letras."""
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


def build_lyrics_document(words: list[dict], language: str, language_source: str, language_confidence: float | None,
                          model: str, compute_type: str, duration_seconds: float) -> dict:
    """Documento de letra: versos por frase y pausa, con sus palabras y sílabas. `words` lleva text, start, end, score
    y chars (cada letra con start y end, o None si no se alineó). La confianza del idioma es None si estaba fijado."""
    verses = []
    for verse_words in split_into_verses(words):
        entries = [build_word_entry(word, language) for word in verse_words]
        fill_verse_syllables(entries)
        verses.append({"start": first_known([word["start"] for word in entries]),
                       "end": last_known([word["end"] for word in entries]), "words": entries})
    return {
        "version": LYRICS_FORMAT_VERSION, "language": language, "language_source": language_source,
        "language_confidence": language_confidence, "model": model, "compute_type": compute_type, "duration_seconds": round(duration_seconds, 1),
        "verses": verses,
    }


def read_fixed_language(work_document: dict) -> str | None:
    """Idioma fijado en obra.json (clave `lyrics_language`, código como "es"); None si no hay, para que Whisper lo detecte."""
    value = work_document.get(LYRICS_LANGUAGE_KEY)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise CodedError("lyrics-bad-language", f"{LYRICS_LANGUAGE_KEY}={value!r}")
    return value.strip().lower()


def write_lyrics_document(path: Path, document: dict) -> None:
    """Escribe el documento a un temporal y lo renombra: la presencia del archivo dice que la etapa terminó."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)
