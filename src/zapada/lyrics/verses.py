"""Versos de la letra a partir de las palabras con tiempo: se parte en la puntuación fuerte (fin de frase) y en las
pausas reales, y un verso largo se parte en su pausa más larga. Nunca se corta una palabra."""
from __future__ import annotations

STRONG_PUNCTUATION = (".", "!", "?", "…")
CLOSING_MARKS = ('"', "”", "»", ")", "'")
PAUSE_SECONDS = 1.0         # pausa entre palabras que parte un verso aunque no haya puntuación
MAX_WORDS_PER_VERSE = 12    # largo máximo de un verso; más largo, se parte en la pausa más larga


def ends_sentence(word: dict) -> bool:
    """La palabra termina una frase según la puntuación que devolvió Whisper (saltando comillas y paréntesis)."""
    text = str(word.get("text", "")).rstrip("".join(CLOSING_MARKS))
    return text.endswith(STRONG_PUNCTUATION)


def gap_before(previous: dict, word: dict) -> float | None:
    """Segundos entre el fin de una palabra y el inicio de la siguiente; None si falta algún tiempo."""
    if previous.get("end") is None or word.get("start") is None:
        return None
    # redondeado: el ruido de coma flotante no debe elegir una pausa inexistente
    return round(word["start"] - previous["end"], 6)


def split_sentences_and_pauses(words: list[dict], pause_seconds: float) -> list[list[dict]]:
    """Primer corte: tras cada fin de frase y en cada pausa real de al menos `pause_seconds`."""
    verses: list[list[dict]] = []
    for word in words:
        if verses:
            previous = verses[-1][-1]
            gap = gap_before(previous, word)
            is_pause = gap is not None and gap >= pause_seconds
            if not (ends_sentence(previous) or is_pause):
                verses[-1].append(word)
                continue
        verses.append([word])
    return verses


def split_long_verse(verse: list[dict], max_words: int) -> list[list[dict]]:
    """Parte un verso de más de `max_words` en su pausa más larga (la más cercana al medio si hay empate), recursivo."""
    if len(verse) <= max_words:
        return [verse]
    middle = len(verse) / 2
    best_index = None
    best_key = None
    for index in range(1, len(verse)):
        gap = gap_before(verse[index - 1], verse[index])
        # sin tiempos no hay pausa: se elige la posición más central
        key = (gap if gap is not None else -1.0, -abs(index - middle))
        if best_key is None or key > best_key:
            best_index, best_key = index, key
    return split_long_verse(verse[:best_index], max_words) + split_long_verse(verse[best_index:], max_words)


def split_into_verses(words: list[dict], pause_seconds: float = PAUSE_SECONDS,
                      max_words: int = MAX_WORDS_PER_VERSE) -> list[list[dict]]:
    """Versos de una lista de palabras (dicts con text, start y end): por frase y pausa real, y luego por largo."""
    verses: list[list[dict]] = []
    for verse in split_sentences_and_pauses(words, pause_seconds):
        verses.extend(split_long_verse(verse, max_words))
    return verses
