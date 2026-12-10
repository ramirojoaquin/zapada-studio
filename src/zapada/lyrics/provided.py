"""Letra elegida por el usuario (COMP-16) hecha documento: la parte sin WhisperX de alinear un texto dado con la voz.

El motor (`engines/lyrics/transcribe_lyrics.py`) arma las ventanas con `alignment_segments`, las alinea con el modelo
de alineación del idioma (sin transcribir) y devuelve las palabras con tiempo; acá se las agrupa en los versos que dio
el usuario y se escribe el documento de `lyrics.json`. Sin modelo de alineación del idioma, una letra con tiempo sale
por versos con los tiempos que traía. Solo usa la biblioteca estándar.
"""
from __future__ import annotations

from zapada.errors import CodedError
from zapada.lyrics.document import (
    ALIGNMENT_VERSE,
    ALIGNMENT_WORD,
    LyricsHeader,
    build_word_entry,
    fill_verse_syllables,
    first_known,
    last_known,
    untimed_words,
)
from zapada.lyrics.sources import ProvidedLyrics
from zapada.lyrics.verses import split_into_verses

# Una letra con tiempo se alinea verso por verso en su ventana (hasta el verso siguiente); el último, hasta esta
# duración.
LAST_LINE_WINDOW_SECONDS = 10.0
MIN_WINDOW_SECONDS = 0.5
# Alrededor de un verso que se realinea (el motor la agranda para no cortar una palabra que se movió).
REALIGN_PADDING_SECONDS = 1.0


def alignment_segments(provided: ProvidedLyrics, duration: float) -> list[dict]:
    """Ventanas para `whisperx.align`: con tiempo, un segmento por verso desde su marca hasta la del verso siguiente
    (el último, hasta LAST_LINE_WINDOW_SECONDS o el fin de la voz); sin tiempo, un solo segmento con todo el texto sobre
    toda la voz."""
    if not provided.is_synced:
        return [{"text": " ".join(line.text for line in provided.lines), "start": 0.0, "end": duration}]
    segments = []
    for index, line in enumerate(provided.lines):
        start = min(line.start, max(duration - MIN_WINDOW_SECONDS, 0.0))
        following = provided.lines[index
                                   + 1].start if index + 1 < len(provided.lines) else start + LAST_LINE_WINDOW_SECONDS
        end = min(max(following, start + MIN_WINDOW_SECONDS), duration)
        segments.append({"text": line.text, "start": start, "end": end})
    return segments


def group_words_by_line(words: list[dict], line_texts: list[str]) -> list[list[dict]] | None:
    """Reparte las palabras alineadas en los versos del usuario según cuántas palabras tiene cada uno; None si las
    cantidades no coinciden (el motor perdió o partió una palabra), para que el llamador corte los versos por su
    cuenta."""
    counts = [len(text.split()) for text in line_texts]
    if sum(counts) != len(words):
        return None
    groups, cursor = [], 0
    for count in counts:
        groups.append(words[cursor:cursor + count])
        cursor += count
    return groups


def build_verse_entry(verse_words: list[dict], language: str) -> dict:
    """Un verso con sus palabras y sílabas. Sin ningún tiempo conocido, el verso no lo tiene (lo completa el visor)."""
    entries = [build_word_entry(word, language) for word in verse_words]
    fill_verse_syllables(entries)
    return {"start": first_known([word["start"] for word in entries]),
            "end": last_known([word["end"] for word in entries]), "words": entries}


def build_provided_document(provided: ProvidedLyrics, words: list[dict], header: LyricsHeader,
                            align_model: str) -> dict:
    """Documento por palabra de la letra elegida: un verso por línea del usuario si las palabras alineadas coinciden con
    el texto; si no, los versos que cortan las pausas y la puntuación, como la letra de Whisper."""
    groups = group_words_by_line(words, [line.text for line in provided.lines])
    if groups is None:
        groups = split_into_verses(words)
    verses = [build_verse_entry(group, header.language) for group in groups if group]
    return {**header.to_payload(ALIGNMENT_WORD, align_model), "verses": verses}


def build_provided_verse_document(provided: ProvidedLyrics, header: LyricsHeader) -> dict:
    """Documento por versos de una letra con tiempo, para un idioma sin modelo de alineación libre: cada verso va de su
    marca a la siguiente y sus palabras quedan sin tiempo. Una letra sin tiempo no se puede poner en un idioma así
    (`lyrics-text-needs-timing`)."""
    if not provided.is_synced:
        raise CodedError("lyrics-text-needs-timing", language=header.language)
    verses = []
    for index, line in enumerate(provided.lines):
        following = provided.lines[index + 1].start if index + 1 < len(provided.lines) else None
        end = following if following is not None else min(line.start + LAST_LINE_WINDOW_SECONDS,
                                                          header.duration_seconds)
        entries = [build_word_entry(word, header.language) for word in untimed_words(line.text)]
        verses.append({"start": round(line.start, 3), "end": round(max(end, line.start), 3), "words": entries})
    return {**header.to_payload(ALIGNMENT_VERSE, None), "verses": verses}
