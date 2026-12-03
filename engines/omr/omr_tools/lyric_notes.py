"""Pone las sílabas de la letra (lyrics.json) en las notas de la voz principal: cada sílaba va en la nota que empieza
más cerca de su inicio, dentro de una ventana, y una nota lleva una sola. Lógica pura."""
from __future__ import annotations

from bisect import bisect_left

MAX_SYLLABLE_OFFSET = 0.35  # segundos entre el inicio de la sílaba y el de su nota


def syllable_texts(document: dict) -> list[tuple[float, str]]:
    """(inicio, texto) de cada sílaba con tiempo, en orden. Las de una palabra partida llevan guion: al final si la
    palabra sigue y al principio si viene de otra sílaba (`Me-`, `-lo-`, `-di`); build_score lo vuelve begin, middle y end."""
    syllables = []
    for verse in document.get("verses", []):
        for word in verse.get("words", []):
            pieces = word.get("syllables") or []
            for index, piece in enumerate(pieces):
                start, text = piece.get("start"), (piece.get("text") or "").strip()
                if start is None or not text:
                    continue
                joined = ("-" if index > 0 else "") + text + ("-" if index < len(pieces) - 1 else "")
                syllables.append((float(start), joined))
    return sorted(syllables, key=lambda syllable: syllable[0])


def attach_lyrics(notes: list[dict], document: dict) -> tuple[list[dict], int]:
    """Las notas (ordenadas por inicio) con su sílaba en `lyric`, y cuántas sílabas quedaron sin nota."""
    starts = [note["start"] for note in notes]
    lyrics: dict[int, str] = {}
    unplaced = 0
    for start, text in syllable_texts(document):
        first = bisect_left(starts, start - MAX_SYLLABLE_OFFSET)
        candidates = []
        for index in range(first, len(notes)):
            if starts[index] > start + MAX_SYLLABLE_OFFSET:
                break
            if index not in lyrics:
                candidates.append((abs(starts[index] - start), index))
        if candidates:
            lyrics[min(candidates)[1]] = text
        else:
            unplaced += 1
    return [dict(note, lyric=lyrics[index]) if index in lyrics else note for index, note in enumerate(notes)], unplaced
