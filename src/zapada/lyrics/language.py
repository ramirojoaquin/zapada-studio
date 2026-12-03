"""Idioma de la letra a partir de la detección de Whisper en varias ventanas de la canción.

Una sola ventana (la intro de una canción suele ser instrumental) puede dar otro idioma: por eso se suman las
probabilidades de todas las ventanas y gana la de mayor suma.
"""
from __future__ import annotations


def pick_language(window_probabilities: list[dict[str, float]]) -> tuple[str, float]:
    """Idioma con mayor suma de probabilidades entre ventanas, y su confianza (su promedio entre ventanas)."""
    if not window_probabilities:
        raise ValueError("no hay ventanas para detectar el idioma")
    totals: dict[str, float] = {}
    for probabilities in window_probabilities:
        for language, probability in probabilities.items():
            totals[language] = totals.get(language, 0.0) + probability
    best = max(totals, key=totals.get)
    return best, round(totals[best] / len(window_probabilities), 3)


# Los 100 idiomas que reconoce Whisper large-v3, en el orden de su tokenizador (faster_whisper.tokenizer, el que usa
# WhisperX). Son los que se pueden fijar en `lyrics_language`; los que no tienen modelo de alineación libre
# (zapada.lyrics.align_models) salen por versos.
WHISPER_LANGUAGES = (
    "af", "am", "ar", "as", "az", "ba", "be", "bg", "bn", "bo", "br", "bs", "ca", "cs", "cy", "da", "de", "el", "en",
    "es", "et", "eu", "fa", "fi", "fo", "fr", "gl", "gu", "ha", "haw", "he", "hi", "hr", "ht", "hu", "hy", "id", "is",
    "it", "ja", "jw", "ka", "kk", "km", "kn", "ko", "la", "lb", "ln", "lo", "lt", "lv", "mg", "mi", "mk", "ml", "mn",
    "mr", "ms", "mt", "my", "ne", "nl", "nn", "no", "oc", "pa", "pl", "ps", "pt", "ro", "ru", "sa", "sd", "si", "sk",
    "sl", "sn", "so", "sq", "sr", "su", "sv", "sw", "ta", "te", "tg", "th", "tk", "tl", "tr", "tt", "uk", "ur", "uz",
    "vi", "yi", "yo", "zh", "yue",
)
