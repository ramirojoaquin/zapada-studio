"""Tuner (COMP-02): the pitch of what comes in through the microphone as a note and deviation in cents, without Qt.

SwiftF0 (MIT, on CPU) gives the coarse pitch and whether there is a pitched sound; its 16 ms frames are off by up to
about 10 cents with a pure tone, so the pitch is refined on the audio at its original frequency with the spectrum's peak
(Hann window, zero padding and magnitude interpolation), which on a clean tone ends up within 1 cent.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

STANDARD_REFERENCE_HZ = 440.0
MIDI_A4 = 69
CENTS_PER_SEMITONE = 100.0
SEMITONES_PER_OCTAVE = 12
# Audio window that is analyzed: 0.25 s is enough for about 20 cycles of a guitar's low E (82 Hz).
ANALYSIS_SECONDS = 0.25
# Below this level (dBFS, the window's RMS) there is nothing to tune: silence or background noise.
MIN_LEVEL_DB = -55.0
# SwiftF0 confidence from which the window has a pitched sound. A low pure tone (82 Hz) reaches 0.45, below the 0.5 of
# its voice calibration.
MIN_CONFIDENCE = 0.3
# Partials that are looked at to refine the pitch and how far from the one the coarse pitch counts its peak is searched.
PARTIAL_COUNT = 4
PEAK_SEARCH_CENTS = 70.0
# Zero padding of the window before the FFT (a power of 2 above 8 times the length).
ZERO_PADDING_FACTOR = 8
# How far from its bin the interpolated peak may land: a parabola through a real maximum never goes past half a bin.
MAX_PEAK_OFFSET_BINS = 0.5
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


@dataclass(frozen=True, slots=True)
class PitchReading:
    """The nearest note (MIDI), how many cents it deviates (-50 to +50) and the measured frequency."""

    midi_note: int
    cents: float
    frequency_hz: float
    level_db: float


def frequency_to_midi(frequency_hz: float, reference_hz: float = STANDARD_REFERENCE_HZ) -> float:
    return MIDI_A4 + SEMITONES_PER_OCTAVE * math.log2(frequency_hz / reference_hz)


def midi_to_frequency(midi_note: float, reference_hz: float = STANDARD_REFERENCE_HZ) -> float:
    return reference_hz * 2.0 ** ((midi_note - MIDI_A4) / SEMITONES_PER_OCTAVE)


def nearest_note(frequency_hz: float, reference_hz: float = STANDARD_REFERENCE_HZ) -> tuple[int, float]:
    """The nearest chromatic note and the deviation in cents (positive: the frequency is high)."""
    midi = frequency_to_midi(frequency_hz, reference_hz)
    note = round(midi)
    return note, (midi - note) * CENTS_PER_SEMITONE


def nearest_target(frequency_hz: float, targets: tuple[int, ...],
                   reference_hz: float = STANDARD_REFERENCE_HZ) -> tuple[int, float]:
    """Of the given notes (the open strings), the nearest in cents and the deviation from it."""
    midi = frequency_to_midi(frequency_hz, reference_hz)
    note = min(targets, key=lambda candidate: abs(midi - candidate))
    return note, (midi - note) * CENTS_PER_SEMITONE


def note_name(midi_note: int) -> str:
    """Name in English notation with scientific octave: 69 is A4, 60 is C4."""
    return f"{NOTE_NAMES[midi_note % SEMITONES_PER_OCTAVE]}{midi_note // SEMITONES_PER_OCTAVE - 1}"


def level_db(window: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(window)))) if len(window) else 0.0
    return 20.0 * math.log10(rms) if rms > 0.0 else -math.inf


def refine_frequency(window: np.ndarray, sample_rate: int, coarse_hz: float) -> float:
    """Fundamental frequency with a fraction-of-a-cent precision from the coarse pitch: the strongest partial among
    the first ones is taken (near where it would fall according to `coarse_hz`), its peak is interpolated and it is
    divided by its order number."""
    length = len(window)
    spectrum = np.abs(np.fft.rfft(window * np.hanning(length), n=padded_length(length)))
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


def padded_length(length: int) -> int:
    return 1 << math.ceil(math.log2(length * ZERO_PADDING_FACTOR))


def _interpolated_peak(spectrum: np.ndarray, peak: int) -> float:
    """Fractional position of the peak: a parabola through the logarithms of the magnitude of 3 bins (the zero-padded
    Hann window looks like a Gaussian in the logarithm). The vertex of a real maximum lies within half a bin; at the
    edge of the search range the bin may sit on a slope, where the parabola opens upwards or is almost flat and its
    vertex lands anywhere, even at a negative frequency: there the bin itself is the answer."""
    left, center, right = (math.log(max(float(spectrum[peak + step]), 1e-30)) for step in (-1, 0, 1))
    curvature = left - 2.0 * center + right
    if curvature >= 0.0:
        return peak
    offset = 0.5 * (left - right) / curvature
    return peak + min(MAX_PEAK_OFFSET_BINS, max(-MAX_PEAK_OFFSET_BINS, offset))


class PitchDetector:
    """Pitch of a mono audio window. It loads SwiftF0 the first time it is needed (a single ONNX Runtime thread: the
    tuner must not take CPU from playback)."""

    def __init__(self) -> None:
        self._model = None

    def detect(self, window: np.ndarray, sample_rate: int, reference_hz: float = STANDARD_REFERENCE_HZ
               ) -> PitchReading | None:
        """The window's reading, or None if it is silence or has no pitched sound."""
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
