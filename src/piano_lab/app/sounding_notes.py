"""Qué notas suenan en un instante, para el pentagrama fijo y el panel de acordes: las tocadas y las que ya se
soltaron pero sigue sosteniendo el pedal derecho."""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence

import numpy as np

from piano_lab.app.keyboard import HandNoteIndex

# Fuentes que salen de transcribir audio: traen notas espurias (muy cortas o casi inaudibles) que el visor descarta.
TRANSCRIBED_SOURCES = frozenset({"audio", "piano-stem"})
# Una nota transcripta más corta que esto es ruido de la transcripción, no una nota tocada.
MIN_TRANSCRIBED_SECONDS = 0.06
# Una nota transcripta con velocidad conocida y menor que esta es casi inaudible y no se muestra.
MIN_TRANSCRIBED_VELOCITY = 20
# La nota sigue encendida un instante tras su final, para que un staccato no parpadee.
RELEASE_HOLD_SECONDS = 0.1


def _keep_audible(index: HandNoteIndex, positions: np.ndarray, is_transcribed: bool) -> np.ndarray:
    """Máscara de las notas de `positions` que se muestran: en una transcripción, sin las demasiado cortas o suaves."""
    keep = np.ones(len(positions), dtype=bool)
    if is_transcribed:
        velocities = index.velocities[positions]
        keep &= (index.ends[positions] - index.starts[positions]) >= MIN_TRANSCRIBED_SECONDS
        keep &= (velocities == 0) | (velocities >= MIN_TRANSCRIBED_VELOCITY)
    return keep


def find_sounding_notes(index: HandNoteIndex, seconds: float, is_transcribed: bool) -> tuple[tuple[int, int], ...]:
    """Pares (altura, mano) ordenados y sin repetir de las notas que suenan en `seconds` o que acabaron hace menos de
    RELEASE_HOLD_SECONDS. Con `is_transcribed` se descartan las notas demasiado cortas o demasiado suaves."""
    positions = index.visible_positions(seconds - RELEASE_HOLD_SECONDS, seconds)
    if len(positions) == 0:
        return ()
    keep = _keep_audible(index, positions, is_transcribed)
    pairs = zip(index.pitches[positions][keep].tolist(), index.hands[positions][keep].tolist())
    return tuple(sorted(set(pairs)))


def sort_pedal_spans(spans: Sequence[dict] | None) -> tuple[tuple[float, float], ...]:
    """Tramos de pedal de notes.json ({"start", "end"}) como pares (inicio, fin) ordenados por inicio."""
    return tuple(sorted((float(span["start"]), float(span["end"])) for span in spans or []))


def find_pedal_start(spans: Sequence[tuple[float, float]], seconds: float) -> float | None:
    """Desde cuándo está pisado el pedal en `seconds` (el último apoyo), o None si está arriba. `spans` ordenados."""
    position = bisect_right(spans, (seconds, float("inf"))) - 1
    if position < 0:
        return None
    start, end = spans[position]
    return start if start <= seconds < end else None


def find_held_notes(index: HandNoteIndex, spans: Sequence[tuple[float, float]], seconds: float,
                    is_transcribed: bool) -> tuple[tuple[int, int], ...]:
    """Pares (altura, mano) que solo sostiene el pedal en `seconds`: empezaron después del último apoyo del pedal
    (que sigue pisado) y ya terminaron. No repite las alturas que suenan (`find_sounding_notes`); con el pedal arriba,
    o vuelto a pisar después de que empezaron, no hay ninguna."""
    pedal_start = find_pedal_start(spans, seconds)
    if pedal_start is None:
        return ()
    first = int(np.searchsorted(index.starts, pedal_start, side="left"))
    last = int(np.searchsorted(index.starts, seconds, side="right"))
    positions = np.arange(first, last)
    positions = positions[index.ends[positions] <= seconds - RELEASE_HOLD_SECONDS]
    if len(positions) == 0:
        return ()
    keep = _keep_audible(index, positions, is_transcribed)
    sounding = {pitch for pitch, _hand in find_sounding_notes(index, seconds, is_transcribed)}
    pairs = {(pitch, hand) for pitch, hand in zip(index.pitches[positions][keep].tolist(),
                                                  index.hands[positions][keep].tolist()) if pitch not in sounding}
    by_pitch = {pitch: hand for pitch, hand in sorted(pairs)}
    return tuple(sorted(by_pitch.items()))
