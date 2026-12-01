"""Qué notas suenan en un instante, para el pentagrama fijo y el panel de acordes."""
from __future__ import annotations

import numpy as np

from piano_lab.app.keyboard import HandNoteIndex

# Fuentes que salen de transcribir audio: traen notas espurias (muy cortas o casi inaudibles) que el visor descarta.
TRANSCRIBED_SOURCES = frozenset({"audio"})
# Una nota transcripta más corta que esto es ruido de la transcripción, no una nota tocada.
MIN_TRANSCRIBED_SECONDS = 0.06
# Una nota transcripta con velocidad conocida y menor que esta es casi inaudible y no se muestra.
MIN_TRANSCRIBED_VELOCITY = 20
# La nota sigue encendida un instante tras su final, para que un staccato no parpadee.
RELEASE_HOLD_SECONDS = 0.1


def find_sounding_notes(index: HandNoteIndex, seconds: float, is_transcribed: bool) -> tuple[tuple[int, int], ...]:
    """Pares (altura, mano) ordenados y sin repetir de las notas que suenan en `seconds` o que acabaron hace menos de
    RELEASE_HOLD_SECONDS. Con `is_transcribed` se descartan las notas demasiado cortas o demasiado suaves."""
    positions = index.visible_positions(seconds - RELEASE_HOLD_SECONDS, seconds)
    if len(positions) == 0:
        return ()
    starts, ends = index.starts[positions], index.ends[positions]
    keep = np.ones(len(positions), dtype=bool)
    if is_transcribed:
        velocities = index.velocities[positions]
        keep &= (ends - starts) >= MIN_TRANSCRIBED_SECONDS
        keep &= (velocities == 0) | (velocities >= MIN_TRANSCRIBED_VELOCITY)
    pairs = zip(index.pitches[positions][keep].tolist(), index.hands[positions][keep].tolist())
    return tuple(sorted(set(pairs)))
