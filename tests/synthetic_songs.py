"""Canciones sintéticas con secciones y acordes conocidos, para medir y probar el análisis (no es un test)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 22050
BAR_SECONDS = 2.0
NOTE_NAMES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


@dataclass(frozen=True)
class SectionStyle:
    """Cómo suena una sección: acordes (uno por compás, se repiten), armónicos del timbre, volumen y pulso."""

    progression: tuple[str, ...]
    harmonics: int
    gain: float
    is_pulsed: bool = False


INTRO = SectionStyle(("C",), 2, 0.12)
VERSE = SectionStyle(("C", "Am", "F", "G"), 3, 0.3)
CHORUS = SectionStyle(("F", "G", "C", "Am"), 7, 0.5, True)
BRIDGE = SectionStyle(("Em", "Bm", "Dm", "G"), 4, 0.35)
OUTRO = SectionStyle(("C",), 2, 0.12)

# Una canción típica: nombre de cada sección, su estilo y su largo en compases.
POP_SONG = (("intro", INTRO, 4), ("verse", VERSE, 8), ("chorus", CHORUS, 8), ("verse", VERSE, 8),
            ("chorus", CHORUS, 8), ("bridge", BRIDGE, 8), ("chorus", CHORUS, 8), ("outro", OUTRO, 4))


def chord_pitch_classes(symbol: str) -> list[int]:
    root = NOTE_NAMES[symbol[0]]
    is_minor = symbol.endswith("m")
    return [root, (root + (3 if is_minor else 4)) % 12, (root + 7) % 12]


def chord_samples(symbol: str, style: SectionStyle, seconds: float) -> np.ndarray:
    time = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    signal = np.zeros_like(time)
    for index, pitch_class in enumerate(chord_pitch_classes(symbol)):
        midi = (48 if index else 36) + pitch_class
        frequency = 440.0 * 2.0 ** ((midi - 69) / 12.0)
        for harmonic in range(1, style.harmonics + 1):
            signal += np.sin(2 * np.pi * frequency * harmonic * time) / harmonic
    envelope = np.minimum(1.0, time * 40.0) * np.minimum(1.0, (seconds - time) * 40.0)
    if style.is_pulsed:
        envelope = envelope * (0.6 + 0.4 * (np.floor(time * 4) % 2))
    return style.gain * signal / max(1.0, float(np.abs(signal).max())) * envelope


def render_song(sections=POP_SONG) -> tuple[np.ndarray, list[tuple[str, float, float]]]:
    """El audio y la lista (nombre, inicio, fin) de sus secciones."""
    pieces, truth, cursor = [], [], 0.0
    for name, style, bars in sections:
        pieces.extend(chord_samples(style.progression[bar % len(style.progression)], style, BAR_SECONDS)
                      for bar in range(bars))
        truth.append((name, cursor, cursor + bars * BAR_SECONDS))
        cursor += bars * BAR_SECONDS
    return np.concatenate(pieces).astype(np.float32), truth


def truth_boundaries(truth: list[tuple[str, float, float]]) -> list[float]:
    return [end for _, _, end in truth[:-1]]
