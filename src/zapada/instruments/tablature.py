"""Tablatura sin interfaz: cuerda y traste de cada nota de una parte en un instrumento de cuerdas con trastes.

Cada nota va a una cuerda y un traste elegidos con el algoritmo de digitación de F3 (`instruments.fretted`, Viterbi
con costos de tocabilidad). Antes, la regla de rango (VIS-06) corre de octava la nota que no entra en el instrumento;
cuántas se corrieron lo dice la barra del visor. El acorde que tiene más notas que cuerdas se queda con las más agudas.

La pieza se corta en tramos independientes (en los silencios o cada `MAX_SEGMENT_EVENTS` eventos) para que el
Viterbi, cuadrático en estados por evento, quede lineal en la cantidad de notas.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from zapada.instruments.fretted import assign_frets, candidate_positions, prefer_zone
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range

ONSET_TOLERANCE_SECONDS = 0.03
SEGMENT_GAP_SECONDS = 0.5
MAX_SEGMENT_EVENTS = 48
CROWDED_CHORD_NOTES = 3


@dataclass(frozen=True)
class TabNotes:
    """Las notas ya puestas en el mástil, ordenadas por inicio. `strings` es el índice de la cuerda en la afinación
    de la ficha (0 la más grave); `octaves`, cuántas octavas se corrió cada nota para entrar (VIS-06). `dropped`
    cuenta las notas que no entran en ninguna octava o que sobran en un acorde."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    strings: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    frets: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    octaves: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    dropped: int = 0
    velocities: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))

    def __len__(self) -> int:
        return len(self.starts)

    @property
    def shifted_count(self) -> int:
        return int(np.count_nonzero(self.octaves))

    def octave_shift(self) -> int:
        return most_common_shift(self.octaves)


def most_common_shift(octaves: np.ndarray) -> int:
    """La corrida más común entre las notas corridas (positiva es hacia arriba), 0 si ninguna se corrió."""
    moved = octaves[octaves != 0]
    if not len(moved):
        return 0
    values, counts = np.unique(moved, return_counts=True)
    return int(values[np.argmax(counts)])


def group_events(starts: np.ndarray, pitches: np.ndarray) -> list[np.ndarray]:
    """Posiciones de las notas agrupadas por ataque (las que empiezan a menos de ONSET_TOLERANCE_SECONDS juntas)."""
    events: list[list[int]] = []
    event_start = -np.inf
    for position in np.argsort(starts, kind="stable"):
        if starts[position] - event_start > ONSET_TOLERANCE_SECONDS:
            events.append([])
            event_start = starts[position]
        events[-1].append(int(position))
    return [np.array(sorted(event, key=lambda position: pitches[position])) for event in events]


def split_segments(events: list[np.ndarray], starts: np.ndarray, ends: np.ndarray) -> list[list[np.ndarray]]:
    segments: list[list[np.ndarray]] = []
    latest_end = -np.inf
    for event in events:
        onset = float(starts[event[0]])
        if not segments or onset - latest_end > SEGMENT_GAP_SECONDS or len(segments[-1]) >= MAX_SEGMENT_EVENTS:
            segments.append([])
        segments[-1].append(event)
        latest_end = max(latest_end, float(ends[event].max()))
    return segments


@dataclass(frozen=True)
class Neck:
    """El mástil con el que se arma la tablatura: afinación, último traste, cejilla y zona preferida (Posición)."""

    tuning: tuple[int, ...]
    frets: int
    capo: int = 0
    zone: tuple[int, int] | None = None


def _playable_event(pitches: list[int], neck: Neck) -> list[int]:
    """Las notas del evento que se pueden tocar juntas: sin repetidas y, si hay más que cuerdas, las más agudas."""
    unique = sorted(set(pitches))
    unique = [pitch for pitch in unique if candidate_positions(pitch, neck.tuning, neck.frets, neck.capo)]
    return unique[-len(neck.tuning):]


def _assign_segment(groups: list[list[int]], neck: Neck):
    """Viterbi del tramo, o None si algún acorde no tiene una asignación sin cuerdas repetidas."""
    try:
        return assign_frets(groups, neck.tuning, neck.frets, neck.capo, neck.zone)
    except ValueError:
        return None


def _greedy_positions(pitches: list[int], neck: Neck) -> list[tuple[int, int] | None]:
    """Respaldo para acordes apretados: de la más aguda a la más grave, cada nota en su traste más bajo de una
    cuerda que quede libre (None si no queda ninguna)."""
    used: set[int] = set()
    chosen: list[tuple[int, int] | None] = []
    for pitch in sorted(pitches, reverse=True):
        options = sorted(prefer_zone(candidate_positions(pitch, neck.tuning, neck.frets, neck.capo), neck.zone),
                         key=lambda position: position.fret)
        option = next((position for position in options if position.string not in used), None)
        if option is not None:
            used.add(option.string)
            chosen.append((option.string, option.fret))
        else:
            chosen.append(None)
    return chosen[::-1]


def instrument_neck(instrument: Instrument, tuning: tuple[int, ...] | None = None, capo: int = 0,
                    zone: tuple[int, int] | None = None) -> Neck:
    """El mástil de una ficha. Una sin trastes (el bajo fretless, `frets` 0) se toca hasta donde llega su rango."""
    tuning = tuning or instrument.strings
    frets = instrument.frets or 0
    if not frets and tuning and instrument.range_high is not None:
        frets = max(0, instrument.range_high - max(tuning))
    return Neck(tuple(tuning), frets, min(capo, frets), zone)


def build_tab_notes(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, instrument: Instrument,
                    transpose: int = 0, neck: Neck | None = None,
                    velocities: np.ndarray | None = None) -> TabNotes:
    """Pone en el mástil del instrumento las notas de una parte (altura real, más la transposición que se ve). Sin
    `neck`, el de la ficha con su primera afinación y sin cejilla. `velocities` (0, desconocida) viaja con cada nota."""
    neck = neck or instrument_neck(instrument)
    tuning = neck.tuning
    if not tuning or not len(starts):
        return TabNotes(dropped=len(starts))
    # Abajo manda el mástil (la afinación elegida y la cejilla); arriba, el rango de la ficha.
    low = min(tuning) + neck.capo
    high = max(low, instrument.range_high)
    shown = np.asarray(pitches, dtype=np.int32) + transpose
    fitted = np.empty_like(shown)
    octaves = np.zeros(len(shown), dtype=np.int16)
    is_fitting = np.ones(len(shown), dtype=bool)
    for position, pitch in enumerate(shown):
        fit = fit_to_range(int(pitch), low, high)
        fitted[position] = fit.midi
        octaves[position] = fit.octaves
        is_fitting[position] = fit.adjustment != RangeAdjustment.NO_FIT
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    kept = np.flatnonzero(is_fitting)
    placed_positions: list[int] = []
    placed_strings: list[int] = []
    placed_frets: list[int] = []
    events = group_events(starts[kept], fitted[kept])
    for segment in split_segments([kept[event] for event in events], starts, ends):
        groups = [_playable_event([int(fitted[position]) for position in event], neck) for event in segment]
        if any(len(group) > CROWDED_CHORD_NOTES for group in groups):
            assigned = None
        else:
            assigned = _assign_segment(groups, neck) if all(groups) else None
        for event, group, event_index in zip(segment, groups, range(len(segment)), strict=False):
            if assigned is not None:
                positions = {note.midi: (note.position.string, note.position.fret) for note in assigned[event_index]}
            else:
                positions = {pitch: place for pitch, place in zip(group, _greedy_positions(group, neck), strict=False)
                             if place is not None}
            taken: set[int] = set()
            for position in event:
                pitch = int(fitted[position])
                if pitch in positions and pitch not in taken:
                    taken.add(pitch)
                    string, fret = positions[pitch]
                    placed_positions.append(int(position))
                    placed_strings.append(string)
                    placed_frets.append(fret)
    order = np.argsort(starts[placed_positions], kind="stable") if placed_positions else np.zeros(0, dtype=int)
    selected = np.asarray(placed_positions, dtype=int)[order]
    strengths = np.zeros(len(shown), dtype=np.int16) if velocities is None else np.asarray(velocities, dtype=np.int16)
    return TabNotes(starts[selected], ends[selected], np.asarray(placed_strings, dtype=np.int16)[order],
                    np.asarray(placed_frets, dtype=np.int16)[order], octaves[selected],
                    len(shown) - len(selected), strengths[selected])
