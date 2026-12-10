"""Qué notas suenan en un instante, para el pentagrama fijo y el panel de acordes: las tocadas y las que ya se
soltaron pero sigue sosteniendo el pedal derecho.

Ninguna nota se pierde por corta: una nota dura en el pentagrama al menos su figura mínima, una semicorchea al tempo de
la obra (la misma figura mínima que la partitura armada desde la transcripción). Así una transcripción de piano en
staccato (una obra de banda: notas de 30 a 50 ms) se ve igual que en el teclado, que las enciende todas."""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence

import numpy as np

from zapada.app.viewers.piano.keyboard import HandNoteIndex

# Fuentes que salen de transcribir audio: traen notas casi inaudibles que el visor descarta si suenan con otras.
TRANSCRIBED_SOURCES = frozenset({"audio", "piano-stem"})
# Una nota transcripta con velocidad conocida y menor que esta es casi inaudible: no se muestra mientras suene otra.
MIN_TRANSCRIBED_VELOCITY = 20
# La nota sigue encendida un instante tras su final, para que un staccato no parpadee.
RELEASE_HOLD_SECONDS = 0.1
# Figura mínima del pentagrama: semicorcheas por negra, y su duración sin mapa de tempo (120 negras por minuto).
SIXTEENTHS_PER_BEAT = 4
DEFAULT_BEAT_SECONDS = 0.5
DEFAULT_MINIMUM_FIGURE_SECONDS = DEFAULT_BEAT_SECONDS / SIXTEENTHS_PER_BEAT


def minimum_figure_seconds(beats: Sequence[float]) -> float:
    """Lo que dura una semicorchea al tempo de la obra: la mediana entre pulsos de su mapa de tempo; sin al menos 2
    pulsos crecientes, a 120 negras por minuto."""
    intervals = np.diff(np.asarray(beats, dtype=float))
    intervals = intervals[intervals > 0]
    if len(intervals) == 0:
        return DEFAULT_MINIMUM_FIGURE_SECONDS
    return float(np.median(intervals)) / SIXTEENTHS_PER_BEAT


def _shown_ends(index: HandNoteIndex, positions: np.ndarray, minimum_seconds: float) -> np.ndarray:
    """Hasta cuándo se muestra cada nota: su final, o su figura mínima si es más corta."""
    return np.maximum(index.ends[positions], index.starts[positions] + minimum_seconds)


def _keep_audible(index: HandNoteIndex, positions: np.ndarray, is_transcribed: bool) -> np.ndarray:
    """Máscara de las notas de `positions` que se muestran: en una transcripción, sin las casi inaudibles, salvo que
    sean las únicas (el pentagrama nunca queda vacío mientras el teclado enciende notas)."""
    keep = np.ones(len(positions), dtype=bool)
    if is_transcribed:
        velocities = index.velocities[positions]
        audible = (velocities == 0) | (velocities >= MIN_TRANSCRIBED_VELOCITY)
        if audible.any():
            keep &= audible
    return keep


def find_sounding_notes(index: HandNoteIndex, seconds: float, is_transcribed: bool,
                        minimum_seconds: float = DEFAULT_MINIMUM_FIGURE_SECONDS) -> tuple[tuple[int, int], ...]:
    """Pares (altura, mano) ordenados y sin repetir de las notas que suenan en `seconds` o que acabaron hace menos de
    RELEASE_HOLD_SECONDS, cada una con al menos `minimum_seconds` (la figura mínima). Con `is_transcribed` se
    descartan las casi inaudibles si suenan junto con otras."""
    positions = index.visible_positions(seconds - RELEASE_HOLD_SECONDS - minimum_seconds, seconds)
    positions = positions[_shown_ends(index, positions, minimum_seconds) > seconds - RELEASE_HOLD_SECONDS]
    if len(positions) == 0:
        return ()
    keep = _keep_audible(index, positions, is_transcribed)
    pairs = zip(index.pitches[positions][keep].tolist(), index.hands[positions][keep].tolist(), strict=True)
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
                    is_transcribed: bool,
                    minimum_seconds: float = DEFAULT_MINIMUM_FIGURE_SECONDS) -> tuple[tuple[int, int], ...]:
    """Pares (altura, mano) que solo sostiene el pedal en `seconds`: empezaron después del último apoyo del pedal
    (que sigue pisado) y ya terminaron. No repite las alturas que suenan (`find_sounding_notes`); con el pedal arriba,
    o vuelto a pisar después de que empezaron, no hay ninguna."""
    pedal_start = find_pedal_start(spans, seconds)
    if pedal_start is None:
        return ()
    first = int(np.searchsorted(index.starts, pedal_start, side="left"))
    last = int(np.searchsorted(index.starts, seconds, side="right"))
    positions = np.arange(first, last)
    positions = positions[_shown_ends(index, positions, minimum_seconds) <= seconds - RELEASE_HOLD_SECONDS]
    if len(positions) == 0:
        return ()
    keep = _keep_audible(index, positions, is_transcribed)
    sounding = {pitch for pitch, _hand in find_sounding_notes(index, seconds, is_transcribed, minimum_seconds)}
    pairs = {(pitch, hand) for pitch, hand in zip(index.pitches[positions][keep].tolist(),
                                                  index.hands[positions][keep].tolist(), strict=True) if pitch not in sounding}
    by_pitch = {pitch: hand for pitch, hand in sorted(pairs)}
    return tuple(sorted(by_pitch.items()))
