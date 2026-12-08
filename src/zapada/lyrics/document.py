"""Archivo de letra (Transcripcion/lyrics/lyrics.json): versos, palabras, sílabas y tiempos. Contrato en docs/formats.md.

Recibe las palabras ya alineadas (texto, inicio, fin, confianza y caracteres con su tiempo, que arma el motor de
WhisperX) y decide el silabeo, el tiempo de cada sílaba y los versos. Solo usa la biblioteca estándar.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.lyrics.sources import SOURCE_WHISPER
from zapada.lyrics.syllables import syllabify_for_language
from zapada.lyrics.verses import split_into_verses

LOGGER = logging.getLogger(__name__)
LYRICS_FORMAT_VERSION = 1
LYRICS_LANGUAGE_KEY = "lyrics_language"
# Palabra por palabra con un modelo de alineación, o por versos con los tiempos de Whisper (idioma sin modelo libre).
ALIGNMENT_WORD = "word"
ALIGNMENT_VERSE = "verse"
# De dónde salió el idioma: fijado en obra.json o detectado por Whisper.
LANGUAGE_FIXED = "fixed"
LANGUAGE_DETECTED = "detected"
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
        for syllable, (start, end) in zip(syllables, times, strict=True):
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


@dataclass(frozen=True)
class LyricsHeader:
    """Cabecera del documento: idioma (fijado o detectado, con su confianza; None si estaba fijado), modelo de Whisper
    y duración de la pista de voz."""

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
            "version": LYRICS_FORMAT_VERSION, "source": self.source, "lrclib_id": self.lrclib_id, "is_edited": False, "language": self.language, "language_source": self.language_source,
            "language_confidence": self.language_confidence, "model": self.model, "compute_type": self.compute_type,
            "duration_seconds": round(self.duration_seconds, 1), "alignment": alignment, "align_model": align_model,
        }


def build_lyrics_document(words: list[dict], header: LyricsHeader, align_model: str) -> dict:
    """Documento de letra alineado por palabra: versos por frase y pausa, con sus palabras y sílabas. `words` lleva
    text, start, end, score y chars (cada letra con start y end, o None si no se alineó); `align_model` es el
    repositorio del modelo de alineación."""
    verses = []
    for verse_words in split_into_verses(words):
        entries = [build_word_entry(word, header.language) for word in verse_words]
        fill_verse_syllables(entries)
        verses.append({"start": first_known([word["start"] for word in entries]),
                       "end": last_known([word["end"] for word in entries]), "words": entries})
    return {**header.to_payload(ALIGNMENT_WORD, align_model), "verses": verses}


def untimed_words(text: str) -> list[dict]:
    """Palabras de un texto de Whisper sin tiempo propio (sin alineación no hay tiempo por palabra ni por letra)."""
    return [{"text": token, "start": None, "end": None, "score": None, "chars": []} for token in text.split()]


def build_segment_verses(segment: dict, language: str) -> list[dict]:
    """Versos de un segmento de Whisper sin alinear: se corta por frase y largo como siempre, y el tiempo del segmento
    se reparte entre sus versos por cantidad de letras. Las palabras y sílabas quedan sin tiempo."""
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
    """Documento de letra por versos, para un idioma sin modelo de alineación con licencia libre: los segmentos de
    Whisper (text, start, end) en versos con su tiempo; palabras y sílabas sin tiempo."""
    verses = [verse for segment in segments for verse in build_segment_verses(segment, header.language)]
    return {**header.to_payload(ALIGNMENT_VERSE, None), "verses": verses}


def read_lyrics_document(path: Path) -> dict | None:
    """El archivo de letra como diccionario; None si no se puede leer o no es un objeto JSON (se informa en el log)."""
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
    """Cómo se alineó la letra escrita (`word` o `verse`); un archivo anterior a este campo es por palabra. Un
    archivo ilegible se toma como por palabra: el aviso de "por versos" no aparece."""
    document = read_lyrics_document(path)
    return ALIGNMENT_VERSE if document is not None and document.get("alignment") == ALIGNMENT_VERSE else ALIGNMENT_WORD


REPLACE_EDITED_ARGUMENT = "--replace-edited"


def read_lyrics_source(path: Path) -> str:
    """La fuente de la letra escrita (`whisper`, `lrclib`, `pasted` o `lrc`); un archivo sin el campo, o ilegible, es de
    Whisper."""
    document = read_lyrics_document(path) if path.is_file() else None
    source = document.get("source") if document is not None else None
    return source if isinstance(source, str) and source else SOURCE_WHISPER


def is_lyrics_edited(path: Path) -> bool:
    """Si el usuario corrigió la letra escrita a mano (`is_edited`): rehacerla la pisaría."""
    document = read_lyrics_document(path) if path.is_file() else None
    return document is not None and document.get("is_edited") is True


def ensure_edited_lyrics_can_be_replaced(path: Path, is_replacing_allowed: bool) -> None:
    """Una letra corregida a mano no se pisa si quien lo pide no lo dijo con `--replace-edited` (la app lo agrega
    después de preguntarle al usuario): `lyrics-edited-protected`."""
    if not is_replacing_allowed and is_lyrics_edited(path):
        raise CodedError("lyrics-edited-protected", path=str(path))


@dataclass(frozen=True)
class LyricsLanguage:
    """El idioma con que se hizo una letra: código, si estaba fijado o se detectó, y la confianza de la detección."""

    code: str
    source: str
    confidence: float | None

    def needs_redo(self, fixed_language: str | None) -> bool:
        """Si la letra ya no corresponde al idioma pedido en obra.json: otro idioma fijado, o detección pedida para
        una letra hecha con el idioma fijado. Fijar el mismo idioma que se detectó no cambia nada."""
        if fixed_language is None:
            return self.source == LANGUAGE_FIXED
        return self.code != fixed_language


def read_lyrics_language(path: Path) -> LyricsLanguage | None:
    """El idioma de la letra escrita; None si no hay letra o no se puede leer."""
    if not path.is_file():
        return None
    document = read_lyrics_document(path)
    if document is None or not isinstance(document.get("language"), str):
        return None
    confidence = document.get("language_confidence")
    return LyricsLanguage(document["language"], str(document.get("language_source") or LANGUAGE_DETECTED),
                          confidence if isinstance(confidence, (int, float)) else None)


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
