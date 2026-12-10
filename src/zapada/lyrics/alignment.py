"""Palabras con tiempo a partir de la alineación de WhisperX (letras con su tiempo y confianza). Solo usa la biblioteca
estándar: el motor de letra (engines/lyrics) lo importa después de cargar WhisperX."""
from __future__ import annotations


def group_chars_into_words(chars: list[dict]) -> list[list[dict]]:
    """Agrupa las letras alineadas en palabras (corridas sin espacio)."""
    words: list[list[dict]] = []
    current: list[dict] = []
    for char in chars:
        if char["char"] == " ":
            if current:
                words.append(current)
                current = []
        else:
            current.append(char)
    if current:
        words.append(current)
    return words


def mean_score(timed_chars: list[dict]) -> float | None:
    scores = [char["score"] for char in timed_chars if char.get("score") is not None]
    return round(sum(scores) / len(scores), 3) if scores else None


def words_from_alignment(aligned: dict) -> list[dict]:
    """Palabras de la alineación de WhisperX con su tiempo, confianza y letras (sin espacios), para
    build_lyrics_document."""
    words = []
    for segment in aligned["segments"]:
        segment_words = segment.get("words", [])
        grouped = group_chars_into_words(segment.get("chars") or [])
        for index, chars in enumerate(grouped):
            info = segment_words[index] if len(segment_words) == len(grouped) else {}
            timed = [char for char in chars if char.get("start") is not None]
            start = timed[0]["start"] if timed else info.get("start")
            end = timed[-1]["end"] if timed else info.get("end")
            score = info.get("score")
            if score is None:
                score = mean_score(timed)
            words.append({
                "text": "".join(char["char"] for char in chars), "start": start, "end": end,
                "score": round(score, 3) if score is not None else None,
                "chars": [{"char": char["char"], "start": char.get("start"), "end": char.get("end")} for char in chars],
            })
    return words
