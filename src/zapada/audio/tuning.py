"""Afinador (COMP-02): la altura de lo que entra por el micrófono como nota y desvío en cents, sin Qt.

SwiftF0 (MIT, en CPU) da la altura gruesa y si hay un sonido con altura; sus cuadros de 16 ms se equivocan hasta unos
10 cents con un tono puro, así que la altura se afina sobre el audio a su frecuencia original con el pico del espectro
(ventana Hann, relleno con ceros e interpolación de la magnitud), que en un tono limpio queda a menos de 1 cent.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np

STANDARD_REFERENCE_HZ = 440.0
MIDI_A4 = 69
CENTS_PER_SEMITONE = 100.0
SEMITONES_PER_OCTAVE = 12
# Ventana de audio que se analiza: 0,25 s alcanzan para unas 20 vueltas de un mi grave de guitarra (82 Hz).
ANALYSIS_SECONDS = 0.25
# Por debajo de este nivel (dBFS, RMS de la ventana) no hay nada que afinar: silencio o ruido de fondo.
MIN_LEVEL_DB = -55.0
# Confianza de SwiftF0 desde la que la ventana tiene un sonido con altura. Un tono puro grave (82 Hz) llega a 0,45,
# por debajo del 0,5 de su calibración de voz.
MIN_CONFIDENCE = 0.3
# Parciales que se miran para afinar la altura y qué tan lejos del que cuenta la altura gruesa se busca su pico.
PARTIAL_COUNT = 4
PEAK_SEARCH_CENTS = 70.0
# Relleno con ceros de la ventana antes de la FFT (potencia de 2 por encima de 8 veces el largo).
ZERO_PADDING_FACTOR = 8
# Lectura estable: las últimas lecturas de la misma nota con una dispersión menor a este desvío (cents).
STABILITY_READINGS = 5
STABLE_SPREAD_CENTS = 3.0
# Una lectura de la aguja que dura más que esto sin nueva se da por perdida.
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


@dataclass(frozen=True, slots=True)
class PitchReading:
    """La nota más cercana (MIDI), cuántos cents se desvía (-50 a +50) y la frecuencia medida."""

    midi_note: int
    cents: float
    frequency_hz: float
    level_db: float


def frequency_to_midi(frequency_hz: float, reference_hz: float = STANDARD_REFERENCE_HZ) -> float:
    return MIDI_A4 + SEMITONES_PER_OCTAVE * math.log2(frequency_hz / reference_hz)


def midi_to_frequency(midi_note: float, reference_hz: float = STANDARD_REFERENCE_HZ) -> float:
    return reference_hz * 2.0 ** ((midi_note - MIDI_A4) / SEMITONES_PER_OCTAVE)


def nearest_note(frequency_hz: float, reference_hz: float = STANDARD_REFERENCE_HZ) -> tuple[int, float]:
    """La nota cromática más cercana y el desvío en cents (positivo: la frecuencia está alta)."""
    midi = frequency_to_midi(frequency_hz, reference_hz)
    note = round(midi)
    return note, (midi - note) * CENTS_PER_SEMITONE


def cents_between(frequency_hz: float, target_hz: float) -> float:
    return CENTS_PER_SEMITONE * SEMITONES_PER_OCTAVE * math.log2(frequency_hz / target_hz)


def nearest_target(frequency_hz: float, targets: tuple[int, ...],
                   reference_hz: float = STANDARD_REFERENCE_HZ) -> tuple[int, float]:
    """De las notas dadas (las cuerdas al aire), la más cercana en cents y el desvío respecto de ella."""
    midi = frequency_to_midi(frequency_hz, reference_hz)
    note = min(targets, key=lambda candidate: abs(midi - candidate))
    return note, (midi - note) * CENTS_PER_SEMITONE


def note_name(midi_note: int) -> str:
    """Nombre en notación inglesa con octava científica: 69 es A4, 60 es C4."""
    return f"{NOTE_NAMES[midi_note % SEMITONES_PER_OCTAVE]}{midi_note // SEMITONES_PER_OCTAVE - 1}"


def level_db(window: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(window)))) if len(window) else 0.0
    return 20.0 * math.log10(rms) if rms > 0.0 else -math.inf


def refine_frequency(window: np.ndarray, sample_rate: int, coarse_hz: float) -> float:
    """Frecuencia fundamental con precisión de una fracción de cent a partir de la altura gruesa: se toma el parcial
    más fuerte entre los primeros (cerca de donde caería según `coarse_hz`), se le interpola el pico y se divide por
    su número de orden."""
    length = len(window)
    spectrum = np.abs(np.fft.rfft(window * np.hanning(length), n=_padded_length(length)))
    bin_hz = sample_rate / ((len(spectrum) - 1) * 2)
    margin = 2.0 ** (PEAK_SEARCH_CENTS / (CENTS_PER_SEMITONE * SEMITONES_PER_OCTAVE))
    best: tuple[float, float] | None = None
    for order in range(1, PARTIAL_COUNT + 1):
        expected = coarse_hz * order
        if expected * margin >= sample_rate / 2:
            break
        first, last = int(expected / margin / bin_hz), int(expected * margin / bin_hz) + 1
        peak = first + int(np.argmax(spectrum[first:last]))
        if peak <= 0 or peak >= len(spectrum) - 1:
            continue
        height = float(spectrum[peak])
        if best is None or height > best[0]:
            best = (height, _interpolated_peak(spectrum, peak) * bin_hz / order)
    return coarse_hz if best is None else best[1]


def _padded_length(length: int) -> int:
    return 1 << math.ceil(math.log2(length * ZERO_PADDING_FACTOR))


def _interpolated_peak(spectrum: np.ndarray, peak: int) -> float:
    """Posición fraccionaria del pico: parábola por los logaritmos de la magnitud de 3 bins (la ventana Hann rellenada
    con ceros se parece a una gaussiana en el logaritmo)."""
    left, center, right = (math.log(max(float(spectrum[peak + step]), 1e-30)) for step in (-1, 0, 1))
    curvature = left - 2.0 * center + right
    return peak if curvature == 0.0 else peak + 0.5 * (left - right) / curvature


class PitchDetector:
    """Altura de una ventana de audio mono. Carga SwiftF0 la primera vez que hace falta (un solo hilo de ONNX Runtime:
    el afinador no tiene que quitarle CPU a la reproducción)."""

    def __init__(self) -> None:
        self._model = None

    def detect(self, window: np.ndarray, sample_rate: int, reference_hz: float = STANDARD_REFERENCE_HZ
               ) -> PitchReading | None:
        """La lectura de la ventana, o None si es silencio o no tiene un sonido con altura."""
        level = level_db(window)
        if level < MIN_LEVEL_DB:
            return None
        coarse = self._coarse_frequency(window, sample_rate)
        if coarse is None:
            return None
        frequency = refine_frequency(window, sample_rate, coarse)
        note, cents = nearest_note(frequency, reference_hz)
        return PitchReading(note, cents, frequency, level)

    def _coarse_frequency(self, window: np.ndarray, sample_rate: int) -> float | None:
        if self._model is None:
            from swift_f0 import SwiftF0
            self._model = SwiftF0(threads=1, spin=False)
        result = self._model.detect(window, sample_rate)
        is_voiced = (result.confidence >= MIN_CONFIDENCE) & (result.pitch_hz > 0)
        if not np.any(is_voiced):
            return None
        return float(np.median(result.pitch_hz[is_voiced]))


class StabilityTracker:
    """Cuán estable es la afinación: guarda las últimas lecturas y dice si la misma nota se mantuvo dentro de unos
    pocos cents. Una lectura nula (silencio) la reinicia."""

    def __init__(self, size: int = STABILITY_READINGS, spread_cents: float = STABLE_SPREAD_CENTS) -> None:
        self._recent: deque[tuple[int, float]] = deque(maxlen=size)
        self._spread_cents = spread_cents

    def add(self, note: int | None, cents: float = 0.0) -> None:
        if note is None:
            self._recent.clear()
        else:
            self._recent.append((note, cents))

    @property
    def is_stable(self) -> bool:
        if len(self._recent) < (self._recent.maxlen or 1):
            return False
        notes = {note for note, _ in self._recent}
        values = [cents for _, cents in self._recent]
        return len(notes) == 1 and max(values) - min(values) <= self._spread_cents
