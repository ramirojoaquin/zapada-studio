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
