"""Clic y cuenta previa sin Qt: la grilla de pulsos de la obra y el sintetizador que los suma a la salida del mezclador.

La grilla está en segundos de la obra (no de la salida), así que un cambio de tempo de la obra o de la velocidad de
reproducción no la desplaza: el clic de cada bloque se ubica por la posición y la velocidad que informa el pipeline.
Corre en el proceso del mezclador (zapada.audio.mix_host), dentro del callback de audio: solo numpy, sin bloquear, y
sin reservar memoria por bloque (el búfer de trabajo crece solo si llega un bloque más largo que todos los
anteriores)."""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.errors import CodedError

DEFAULT_BEATS_PER_MEASURE = 4
MIN_BPM = 20.0
MAX_BPM = 300.0
FALLBACK_BEAT_SECONDS = 0.5
CLICK_SECONDS = 0.025
ACCENT_HZ = 1500.0
BEAT_HZ = 1000.0
CLICK_PEAK = 0.6
DEFAULT_CLICK_VOLUME_PERCENT = 80
MAX_COUNT_IN_BARS = 2


@dataclass(frozen=True)
class ClickSettings:
    """Ajustes del clic y de la cuenta previa; por omisión todo apagado."""

    is_enabled: bool = False
    volume_percent: int = DEFAULT_CLICK_VOLUME_PERCENT
    is_muted: bool = False
    count_in_bars: int = 0
    bpm: float | None = None  # None: la grilla sale de los compases de la obra


@dataclass(frozen=True)
class ClickGrid:
    """Pulsos de la obra en segundos, ordenados; `is_accent` marca el primer tiempo de cada compás."""

    times: np.ndarray
    is_accent: np.ndarray

    def __len__(self) -> int:
        return len(self.times)

    def beat_seconds_at(self, seconds: float) -> float:
        """Duración de un pulso en la obra (segundos) en la posición dada: la del pulso que sigue, o la del último."""
        if len(self.times) < 2:
            return FALLBACK_BEAT_SECONDS
        index = int(np.searchsorted(self.times, seconds, side="right"))
        index = min(max(index, 1), len(self.times) - 1)
        return max(1e-3, float(self.times[index] - self.times[index - 1]))

    def measure_beats_at(self, seconds: float) -> int:
        """Pulsos del compás que contiene `seconds` (o el más cercano con acento); 4 si la grilla no los distingue."""
        accents = np.flatnonzero(self.is_accent)
        if len(accents) < 2:
            return DEFAULT_BEATS_PER_MEASURE
        index = int(np.searchsorted(self.times, seconds, side="right")) - 1
        position = int(np.searchsorted(accents, max(index, 0), side="right"))
        position = min(max(position, 1), len(accents) - 1)
        return int(accents[position] - accents[position - 1])

    def beats_between(self, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
        """Tiempos y acentos de los pulsos en [start, end)."""
        low = int(np.searchsorted(self.times, start, side="left"))
        high = int(np.searchsorted(self.times, end, side="left"))
        return self.times[low:high], self.is_accent[low:high]


def grid_from_bpm(bpm: float, duration: float, offset: float = 0.0,
                  beats_per_measure: int = DEFAULT_BEATS_PER_MEASURE) -> ClickGrid:
    """Grilla de tempo fijo: un pulso cada 60/bpm desde `offset` hasta el final de la obra."""
    interval = 60.0 / min(MAX_BPM, max(MIN_BPM, bpm))
    count = max(1, int((duration - offset) / interval) + 1)
    times = offset + interval * np.arange(count)
    return ClickGrid(times, np.arange(count) % beats_per_measure == 0)


def grid_from_downbeats(downbeats: list[float], duration: float,
                        beats_per_measure: int = DEFAULT_BEATS_PER_MEASURE) -> ClickGrid | None:
    """Grilla de los primeros tiempos marcados a mano: cada compás se reparte en partes iguales y, tras el último,
    sigue con el largo del anterior. Con menos de 2 compases no hay tempo que seguir."""
    ordered = sorted(downbeats)
    if len(ordered) < 2:
        return None
    last_length = ordered[-1] - ordered[-2]
    bounds = [*ordered, max(duration, ordered[-1] + last_length)]
    times: list[float] = []
    accents: list[bool] = []
    for start, end in itertools.pairwise(bounds):
        for step in range(beats_per_measure):
            times.append(start + (end - start) * step / beats_per_measure)
            accents.append(step == 0)
    return ClickGrid(np.array(times), np.array(accents, dtype=bool))


def read_tempo_grid_file(path: Path) -> ClickGrid | None:
    """Grilla de `score/<fuente>.tempo.json` (pulsos y compases detectados); None si el archivo no existe o no trae
    pulsos. Un archivo que no se entiende lanza `tempo-map-unreadable`."""
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        beats = np.array([float(value) for value in document["beats"]], dtype=np.float64)
        starts = [int(entry["start_beat"]) for entry in document["measures"]]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CodedError("tempo-map-unreadable", str(error), path=str(path)) from error
    if len(beats) < 2:
        return None
    is_accent = np.zeros(len(beats), dtype=bool)
    is_accent[[start for start in starts if 0 <= start < len(beats)]] = True
    return ClickGrid(beats, is_accent)


def build_click_grid(bpm: float | None, downbeats: list[float], tempo_paths: list[Path],
                     duration: float) -> ClickGrid | None:
    """La grilla del clic: el tempo fijo que pidió la persona; si no, los compases marcados a mano; si no, el mapa de
    tempo de la obra. None cuando la obra no tiene de dónde sacar el pulso."""
    if bpm:
        return grid_from_bpm(bpm, duration)
    manual = grid_from_downbeats(downbeats, duration)
    if manual is not None:
        return manual
    for path in tempo_paths:
        grid = read_tempo_grid_file(path)
        if grid is not None:
            return grid
    return None


def synthesize_click(sample_rate: int, frequency: float) -> np.ndarray:
    """Un golpe corto: seno con caída exponencial y un ataque de 1 ms para que no haga chasquido."""
    frames = int(CLICK_SECONDS * sample_rate)
    moments = np.arange(frames) / sample_rate
    envelope = np.exp(-moments * 5.0 / CLICK_SECONDS)
    attack = int(0.001 * sample_rate)
    envelope[:attack] *= np.linspace(0.0, 1.0, attack)
    return (CLICK_PEAK * envelope * np.sin(2.0 * np.pi * frequency * moments)).astype(np.float32)


class ClickTrack:
    """Suma el clic a un bloque de salida y toca la cuenta previa. Los golpes que no terminan dentro del bloque siguen
    en el próximo."""

    def __init__(self, sample_rate: int) -> None:
        self.sample_rate = sample_rate
        self.is_enabled = False
        self.gain = 1.0
        self._grid: ClickGrid | None = None
        self._loop: tuple[float, float] | None = None
        self._accent = synthesize_click(sample_rate, ACCENT_HZ)
        self._beat = synthesize_click(sample_rate, BEAT_HZ)
        # What the strokes started in a block leave for the next ones: `_tail_frames` frames of `_tail` still sound.
        self._tail = np.zeros(max(len(self._accent), len(self._beat)), dtype=np.float32)
        self._tail_frames = 0
        self._work = np.zeros(0, dtype=np.float32)
        self._count_in: tuple[int, int, int] | None = None  # (pulsos, cuadros por pulso, pulsos por compás)
        self._count_in_frame = 0

    def set_grid(self, grid: ClickGrid | None) -> None:
        self._grid = grid

    def set_loop(self, start: float | None, end: float | None) -> None:
        self._loop = (start, end) if start is not None and end is not None and end > start else None

    def reset(self) -> None:
        """Corta lo que sonaba (un salto o la pausa)."""
        self._tail_frames = 0

    def is_counting_in(self) -> bool:
        return self._count_in is not None

    def start_count_in(self, bars: int, position: float, speed: float) -> bool:
        """Arma `bars` compases de cuenta previa con el tempo que tiene la obra en `position`, a la velocidad de
        reproducción. Devuelve False si no hay grilla de dónde sacar el pulso (no hay cuenta)."""
        if self._grid is None or len(self._grid) == 0 or bars <= 0:
            return False
        per_measure = self._grid.measure_beats_at(position)
        frames_per_beat = max(1, round(self._grid.beat_seconds_at(position) / speed * self.sample_rate))
        self._count_in = (bars * per_measure, frames_per_beat, per_measure)
        self._count_in_frame = 0
        return True

    def cancel_count_in(self) -> None:
        self._count_in = None
        self.reset()

    def render_count_in(self, out: np.ndarray, start: int) -> int:
        """Toca la cuenta previa en `out` desde el cuadro `start` y devuelve cuántos cuadros ocupó; al terminar la cuenta
        deja de estar activa y la salida sigue con la reproducción en el cuadro siguiente."""
        if self._count_in is None:
            return 0
        beats, frames_per_beat, per_measure = self._count_in
        total = beats * frames_per_beat
        used = min(out.shape[1] - start, total - self._count_in_frame)
        clicks = []
        first = -(-self._count_in_frame // frames_per_beat)
        for beat in range(first, beats):
            offset = beat * frames_per_beat - self._count_in_frame
            if offset >= used:
                break
            clicks.append((start + offset, beat % per_measure == 0))
        self._mix(out, clicks)
        self._count_in_frame += used
        if self._count_in_frame >= total:
            self._count_in = None
        return used

    def beat_seconds_at(self, seconds: float) -> float:
        return self._grid.beat_seconds_at(seconds) if self._grid is not None else FALLBACK_BEAT_SECONDS

    def render(self, out: np.ndarray, position: float, speed: float, start: int = 0) -> None:
        """Suma a `out` (canales x cuadros) los pulsos de la obra que caen en el bloque desde el cuadro `start`: el
        bloque empieza en `position` (segundos de la obra) y avanza `speed` segundos de la obra por segundo de salida.
        El loop A-B del pipeline vuelve de B a A dentro del bloque."""
        if not self.is_enabled or self.gain <= 0.0 or self._grid is None:
            self.reset()
            return
        self._mix(out, self._clicks_in_block(out.shape[1] - start, position, speed, start))

    def _mix(self, out: np.ndarray, clicks: list[tuple[int, bool]]) -> None:
        if not clicks and not self._tail_frames:
            return
        frames = out.shape[1]
        length = frames + len(self._tail)
        if len(self._work) < length:
            self._work = np.zeros(length, dtype=np.float32)
        work = self._work[:length]
        work.fill(0.0)
        work[:self._tail_frames] += self._tail[:self._tail_frames]
        end = self._tail_frames
        for offset, is_accent in clicks:
            wave = self._accent if is_accent else self._beat
            work[offset:offset + len(wave)] += wave
            end = max(end, offset + len(wave))
        block = work[:frames]
        block *= self.gain
        out += block
        self._tail_frames = max(0, end - frames)
        self._tail[:self._tail_frames] = work[frames:frames + self._tail_frames]

    def _clicks_in_block(self, frames: int, position: float, speed: float, start: int) -> list[tuple[int, bool]]:
        span = frames * speed / self.sample_rate
        segments: list[tuple[float, float, float]] = []  # (inicio en la obra, fin en la obra, desfase en cuadros)
        if self._loop is not None and self._loop[0] <= position < self._loop[1] < position + span:
            first = self._loop[1] - position
            segments.append((position, self._loop[1], 0.0))
            segments.append((self._loop[0], self._loop[0] + span - first, first / speed * self.sample_rate))
        else:
            segments.append((position, position + span, 0.0))
        clicks = []
        for begin, end, shift in segments:
            times, accents = self._grid.beats_between(begin, end)
            for moment, is_accent in zip(times, accents, strict=True):
                offset = round((moment - begin) / speed * self.sample_rate + shift)
                clicks.append((start + min(max(offset, 0), frames - 1), bool(is_accent)))
        return clicks
