"""Del tiempo de la partitura al tiempo del audio.

Verovio da el mapa de tiempos de la partitura (`renderToTimemap`): para cada instante, qué notas empiezan y cuáles
terminan, medido en negras (`qstamp`). El audio de la obra no sigue ese reloj: una partitura armada desde la
transcripción respeta el pulso del intérprete (`<fuente>.tempo.json`) y una partitura importada suena con el tempo
de su MIDI. Este módulo convierte negras en segundos de audio y responde qué notas suenan en un instante, sin Qt.
"""
from __future__ import annotations

import json
import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import mido
import numpy as np

from zapada.errors import CodedError

REPEAT_SUFFIX = re.compile(r"-rend\d+$")
DEFAULT_MIDI_TEMPO = 500000  # microsegundos por negra (120 negras por minuto), el valor de MIDI sin evento de tempo


class ScoreTimingError(CodedError):
    """No se pudo leer el tempo con el que suena la partitura."""


@dataclass(frozen=True)
class TempoGrid:
    """Pulsos (segundos del audio) y compases (pulso de inicio, pulsos del compás) del `.tempo.json` de una
    partitura."""

    beats: tuple[float, ...]
    measures: tuple[tuple[int, int], ...]


def read_tempo_grid(path: Path) -> TempoGrid:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        beats = tuple(float(value) for value in document["beats"])
        measures = tuple((int(entry["start_beat"]), int(entry["beats"])) for entry in document["measures"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ScoreTimingError("tempo-map-unreadable", str(error), path=str(path)) from error
    return TempoGrid(beats, measures)


class QuarterClock:
    """Reloj lineal por tramos entre puntos (negra, segundo); fuera de los extremos sigue la pendiente del tramo
    más cercano."""

    def __init__(self, quarters: Sequence[float], seconds: Sequence[float]) -> None:
        if len(quarters) != len(seconds) or len(quarters) < 2:
            raise ScoreTimingError("tempo-map-unreadable", "need at least two points", path="")
        self._quarters = np.asarray(quarters, dtype=float)
        self._seconds = np.asarray(seconds, dtype=float)

    @staticmethod
    def _interpolate(value: float, source: np.ndarray, target: np.ndarray) -> float:
        if value <= source[0]:
            slope = (target[1] - target[0]) / (source[1] - source[0]) if source[1] > source[0] else 0.0
            return float(target[0] + (value - source[0]) * slope)
        if value >= source[-1]:
            slope = (target[-1] - target[-2]) / (source[-1] - source[-2]) if source[-1] > source[-2] else 0.0
            return float(target[-1] + (value - source[-1]) * slope)
        return float(np.interp(value, source, target))

    def seconds_at(self, quarter: float) -> float:
        return self._interpolate(quarter, self._quarters, self._seconds)

    def quarter_at(self, seconds: float) -> float:
        return self._interpolate(seconds, self._seconds, self._quarters)


def grid_clock(measure_quarters: Sequence[float], end_quarter: float, grid: TempoGrid) -> QuarterClock:
    """Reloj de una partitura armada desde la transcripción: cada compás ocupa los pulsos que dice el mapa de tempo.

    Si Verovio cuenta otros compases que el mapa (repeticiones desplegadas, por ejemplo), no hay forma de emparejarlos
    uno a uno y se toma cada pulso como una negra."""
    if len(measure_quarters) != len(grid.measures):
        return QuarterClock(range(len(grid.beats)), grid.beats)
    quarters: list[float] = []
    seconds: list[float] = []
    bounds = [*measure_quarters, end_quarter]
    for index, (start_beat, beat_count) in enumerate(grid.measures):
        length = bounds[index + 1] - bounds[index]
        for step in range(beat_count):
            quarters.append(bounds[index] + length * step / beat_count)
            seconds.append(grid.beats[start_beat + step])
    last_start, last_count = grid.measures[-1]
    quarters.append(end_quarter)
    seconds.append(grid.beats[min(last_start + last_count, len(grid.beats) - 1)])
    return QuarterClock(quarters, seconds)


def midi_clock(path: Path, end_quarter: float) -> QuarterClock:
    """Reloj de una partitura importada: el tempo (y sus cambios) del MIDI que suena."""
    try:
        midi = mido.MidiFile(str(path))
    except (OSError, ValueError, EOFError) as error:
        raise ScoreTimingError("tempo-map-unreadable", str(error), path=str(path)) from error
    changes: dict[int, int] = {}
    for track in midi.tracks:
        ticks = 0
        for message in track:
            ticks += message.time
            if message.type == "set_tempo":
                changes[ticks] = message.tempo
    tempo = changes.get(0, DEFAULT_MIDI_TEMPO)
    quarters, seconds = [0.0], [0.0]
    for ticks in sorted(tick for tick in changes if tick > 0):
        quarter = ticks / midi.ticks_per_beat
        if quarter >= end_quarter:
            break
        seconds.append(seconds[-1] + (quarter - quarters[-1]) * tempo / 1_000_000)
        quarters.append(quarter)
        tempo = changes[ticks]
    seconds.append(seconds[-1] + (end_quarter - quarters[-1]) * tempo / 1_000_000)
    quarters.append(end_quarter)
    return QuarterClock(quarters, seconds)


def strip_repeat_suffix(element_id: str) -> str:
    """El id que tiene el elemento en el SVG: Verovio agrega `-rendN` al de las notas de una repetición desplegada."""
    return REPEAT_SUFFIX.sub("", element_id)


class ScoreTiming:
    """Qué suena en cada segundo del audio: notas activas, inicio de cada nota y de cada compás.

    Con `notes` (las de notes.json que traen `score_id`, el id del elemento de Verovio) las notas salen de ahí, o sea
    que la pauta enciende y salta a las mismas notas que dibuja el piano roll. Sin ellas (una partitura armada desde la
    transcripción) salen del mapa de tiempos de Verovio. Los compases salen siempre del mapa, con el reloj."""

    def __init__(self, timemap: Sequence[dict], clock: QuarterClock, notes: Sequence[dict] | None = None) -> None:
        self.clock = clock
        self._starts: dict[str, float] = {}
        self._times: list[float] = []
        self._changes: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        self.measures: list[tuple[str, float]] = []
        for entry in timemap:
            seconds = clock.seconds_at(float(entry["qstamp"]))
            if "measureOn" in entry:
                self.measures.append((entry["measureOn"], seconds))
            if notes is None:
                starting = tuple(entry.get("on", ()))
                self._starts.update({note_id: seconds for note_id in starting})
                self._times.append(seconds)
                self._changes.append((tuple(entry.get("off", ())), starting))
        if notes is not None:
            self._read_notes(notes)
        self._measure_starts = dict(self.measures)
        self._measure_indices = {measure_id: index for index, (measure_id, _seconds) in enumerate(self.measures)}
        self._replayed = 0
        self._active: set[str] = set()
        self._snapshot: frozenset[str] = frozenset()

    def _read_notes(self, notes: Sequence[dict]) -> None:
        """Una entrada del cambio por cada instante en que alguna nota empieza o termina."""
        events: dict[float, tuple[list[str], list[str]]] = {}
        for note in notes:
            note_id = note["score_id"]
            self._starts[note_id] = note["start"]
            self._starts.setdefault(strip_repeat_suffix(note_id), note["start"])
            events.setdefault(note["end"], ([], []))[0].append(note_id)
            events.setdefault(note["start"], ([], []))[1].append(note_id)
        for seconds in sorted(events):
            ending, starting = events[seconds]
            self._times.append(seconds)
            self._changes.append((tuple(ending), tuple(starting)))

    @property
    def end_seconds(self) -> float:
        return self._times[-1] if self._times else 0.0

    def active_ids(self, seconds: float) -> frozenset[str]:
        """Las notas que suenan en ese instante; devuelve el mismo objeto mientras no cambien."""
        target = bisect_right(self._times, seconds)
        if target == self._replayed:
            return self._snapshot
        if target < self._replayed:
            self._replayed = 0
            self._active.clear()
        for index in range(self._replayed, target):
            ending, starting = self._changes[index]
            self._active.difference_update(ending)
            self._active.update(starting)
        self._replayed = target
        self._snapshot = frozenset(self._active)
        return self._snapshot

    def start_seconds(self, element_id: str) -> float | None:
        """Segundo de audio en que empieza una nota o un compás; None si el elemento no suena."""
        start = self._starts.get(element_id)
        return self._measure_starts.get(element_id) if start is None else start

    def measure_index(self, element_id: str) -> int | None:
        """Posición (desde 0, en el orden del mapa de tiempos) del compás con ese id; None si no es un compás."""
        index = self._measure_indices.get(element_id)
        return self._measure_indices.get(strip_repeat_suffix(element_id)) if index is None else index

    def onsets(self) -> list[float]:
        """Los instantes en que empieza alguna nota, en orden."""
        return sorted({self._starts[note_id] for note_id in self._starts})


def interpolate_anchor(
        times: Sequence[float], anchors: Sequence[tuple[float, int]], seconds: float) -> tuple[float, int]:
    """Posición (x, sistema) de un instante entre los puntos (x, sistema) de cada inicio de nota.

    Entre dos puntos del mismo sistema avanza linealmente con el tiempo, así que el cursor no salta de nota en nota;
    antes del primero se queda en él y entre sistemas distintos se queda en el último punto alcanzado."""
    index = bisect_right(times, seconds) - 1
    if index < 0:
        return anchors[0]
    x, system = anchors[index]
    if index + 1 < len(times) and anchors[index + 1][1] == system and times[index + 1] > times[index]:
        progress = (seconds - times[index]) / (times[index + 1] - times[index])
        x += (anchors[index + 1][0] - x) * progress
    return x, system
