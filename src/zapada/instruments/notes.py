"""Nombres de nota y números MIDI (C4 = 60, la convención de la app). Lógica pura."""
from __future__ import annotations

import re

NOTE_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
MIDI_MIN = 0
MIDI_MAX = 127
_PITCH_CLASS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_NOTE_PATTERN = re.compile(r"^([A-G])(#|b)?(-?\d+)$")


def parse_note(name: str) -> int:
    """Convierte un nombre como "Bb3" o "F#5" en número MIDI. Acepta sostenidos y bemoles."""
    match = _NOTE_PATTERN.match(name)
    if match is None:
        raise ValueError(f"nota no válida: {name!r}")
    letter, accidental, octave = match.groups()
    offset = {"#": 1, "b": -1, None: 0}[accidental]
    midi = (int(octave) + 1) * 12 + _PITCH_CLASS[letter] + offset
    if not MIDI_MIN <= midi <= MIDI_MAX:
        raise ValueError(f"nota fuera del rango MIDI: {name!r}")
    return midi


def format_note(midi: int) -> str:
    """Nombre de la nota con el estilo del catálogo (bemoles para Eb, Ab y Bb)."""
    return f"{NOTE_NAMES[midi % 12]}{midi // 12 - 1}"
