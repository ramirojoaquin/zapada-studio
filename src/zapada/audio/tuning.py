"""Tuner: the pitch of what comes in through the microphone as a note and deviation in cents, without Qt.

The coarse pitch comes from the normalized square difference function (McLeod's method, computed with an FFT) on the
shortest window that holds enough cycles of the note: 80 ms for high notes, 160 ms and 250 ms for low ones, so a high
note answers within a few tens of milliseconds while a bass string still gets the 10 cycles it needs. When the
periodicity is not clear (a voice, a noisy room) SwiftF0 (MIT, on CPU) decides on the whole window. Its 16 ms frames are
off by up to about 10 cents with a pure tone, so in both cases the pitch is refined on the audio at its original
frequency with the spectrum's peak (Hann window, zero padding and magnitude interpolation), which on a clean tone ends
up within 1 cent.

The coarse pitch can be an octave off when the fundamental is weak (a low string through a small microphone), so the
partials decide the octave before refining. A single window still wobbles (vibrato, the pluck settling, another string
ringing, the tail of a note in the noise): `PitchTracker` turns the readings into what the tuner shows, holding the note
until another one is heard in a row and averaging the last readings so the needle stays still.
"""
from __future__ import annotations

import math
import threading
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

STANDARD_REFERENCE_HZ = 440.0
MIDI_A4 = 69
CENTS_PER_SEMITONE = 100.0
SEMITONES_PER_OCTAVE = 12
# Audio that is handed to the detector: 0.3 s, enough for 12 cycles of a bass's low E (41 Hz) and its longest stage.
ANALYSIS_SECONDS = 0.3
# Time between readings: about 33 per second, each on the latest window (they overlap), so the tracker has enough of
# them to average without lagging behind the peg.
READING_INTERVAL_SECONDS = 0.03
# Analysis stages (window seconds, lowest pitch the stage may report in Hz): the shortest one that holds at least 12
# cycles. A stage that finds a pitch below its lowest hands over to the next one, which sees more cycles.
ANALYSIS_STAGES = ((0.06, 200.0), (0.1, 120.0), (0.16, 70.0), (ANALYSIS_SECONDS, 0.0))
# Range of the coarse search (Hz): the period lags it looks at, down to the 5-string bass's low B (31 Hz) with margin.
COARSE_MIN_HZ = 27.0
COARSE_MAX_HZ = 2500.0
# The coarse pitch is trusted when the periodicity (the NSDF peak, 1 for a perfectly periodic signal) reaches this.
MIN_CLARITY = 0.7
# SwiftF0 is the costliest step and noise gives it nothing to find: after it hears no pitch it is not asked again for
# this many readings (a note that starts still is found by the periodicity within a stage or two anyway).
SWIFT_SKIPS_AFTER_NOTHING = 3
# A peak of the NSDF counts when it is at least this fraction of the highest one, the first such peak being the period
# (the multiples of the period peak as high, a subharmonic must not win).
NSDF_PEAK_RATIO = 0.9
# Below this level (dBFS, the window's RMS) there is nothing to tune: silence or background noise.
MIN_LEVEL_DB = -55.0
# SwiftF0 confidence from which the window has a pitched sound. A low pure tone (82 Hz) reaches 0.45, below the 0.5 of
# its voice calibration.
MIN_CONFIDENCE = 0.3
# Partials that are looked at to refine the pitch and how far from the one the coarse pitch counts its peak is searched.
PARTIAL_COUNT = 4
PEAK_SEARCH_CENTS = 70.0
# A partial counts as present when its peak reaches this fraction of the strongest of the first partials (-20 dB); the
# lowest present one is the one measured, so the choice does not flip between partials as they decay at different rates.
PRESENT_PARTIAL_RATIO = 0.1
# Octave check: when at least this many of the partials that only a pitch an octave lower would have (half, 1.5, 2.5
# and 3.5 times the coarse pitch) are present, the fundamental is that lower pitch (it was missing or weak).
ODD_HALF_PARTIALS_FOR_LOWER_OCTAVE = 2
# The other way: when none of the odd partials (1, 3, 5, 7) reaches this fraction of the even ones (-30 dB), the coarse
# pitch was an octave too low.
ODD_PARTIAL_RATIO_FOR_HIGHER_OCTAVE = 0.03
# A peak only counts as a partial when it stands this many times above the noise floor (the median of the spectrum up
# to `NOISE_FLOOR_MAX_HZ`): the tail of a note fading into the room noise leaves random peaks that are not partials.
PARTIAL_PROMINENCE = 10.0
NOISE_FLOOR_MAX_HZ = 5000.0
# Lowest pitch the octave check may go down to (below a 5-string bass's low B, 31 Hz).
MIN_FUNDAMENTAL_HZ = 27.0
# Seconds of microphone kept by `SampleRing`.
RING_SECONDS = 0.5
# Zero padding of the window before the FFT (a power of 2 above 8 times the length).
ZERO_PADDING_FACTOR = 8
# How far from its bin the interpolated peak may land: a parabola through a real maximum never goes past half a bin.
MAX_PEAK_OFFSET_BINS = 0.5
# Tracker: a reading this much closer to another note than to the one shown (in semitones) is needed to change note,
# so a tone near the boundary between 2 notes does not flip between them (the shown note holds up to 60 cents away).
NOTE_HYSTERESIS_SEMITONES = 0.2
# Readings in a row that have to agree on another note before it is shown (a stray reading is never shown).
NOTE_CHANGE_READINGS = 2
# The same note an octave (or 2) away needs more readings in a row, half a second: the tail of a note whose fundamental
# sinks into the noise first reads as its octave, which is not a new note.
OCTAVE_CHANGE_READINGS = 16
# Readings that are averaged (the highest and lowest dropped) for the needle: 0.45 s.
SMOOTHING_READINGS = 15
# Fast follow: when this many of the latest readings in a row are further than `FOLLOW_CENTS` from the average on the
# same side, the pitch has moved (a peg being turned) and the average starts over from them.
FOLLOW_READINGS = 3
FOLLOW_CENTS = 6.0
# Readings without a pitch after which the note is considered finished (half a second).
EMPTY_READINGS_TO_CLEAR = 16
# The cents shown as a number only change when the average moves this far from them, so the number does not flicker
# between 2 neighbouring values.
DISPLAY_CENTS_HYSTERESIS = 0.75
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


def note_name(midi_note: int) -> str:
    """Name in English notation with scientific octave: 69 is A4, 60 is C4."""
    return f"{NOTE_NAMES[midi_note % SEMITONES_PER_OCTAVE]}{midi_note // SEMITONES_PER_OCTAVE - 1}"


def level_db(window: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(window)))) if len(window) else 0.0
    return 20.0 * math.log10(rms) if rms > 0.0 else -math.inf


def measure_fundamental(window: np.ndarray, sample_rate: int, coarse_hz: float) -> float | None:
    """Fundamental frequency with a fraction-of-a-cent precision from the coarse pitch: the octave is settled with the
    partials, then the lowest partial that is present (near where it would fall) is interpolated and divided by its
    order number. None when none of its first partials stands out of the noise."""
    spectrum = Spectrum(window, sample_rate)
    fundamental = _settle_octave(spectrum, coarse_hz)
    peaks = [spectrum.partial_peak(fundamental * order) for order in range(1, PARTIAL_COUNT + 1)]
    strongest = max((peak[0] for peak in peaks if peak is not None), default=0.0)
    for order, peak in enumerate(peaks, start=1):
        if peak is not None and peak[0] >= PRESENT_PARTIAL_RATIO * strongest:
            return peak[1] / order
    return None


class Spectrum:
    """Magnitude spectrum of a window (Hann, zero padded) with its noise floor, to look for partials in."""

    def __init__(self, window: np.ndarray, sample_rate: int) -> None:
        self.magnitudes = np.abs(np.fft.rfft(window * _hann(len(window)), n=padded_length(len(window))))
        self.sample_rate = sample_rate
        self.bin_hz = sample_rate / ((len(self.magnitudes) - 1) * 2)
        floor_bins = self.magnitudes[:max(1, int(NOISE_FLOOR_MAX_HZ / self.bin_hz))]
        self.noise_floor = float(np.median(floor_bins))

    def partial_peak(self, expected_hz: float) -> tuple[float, float] | None:
        """The height and interpolated frequency of the peak near `expected_hz`, or None when there is no local
        maximum there (only the slope of a neighbouring partial), it does not stand out of the noise or it is out of
        range."""
        magnitudes = self.magnitudes
        margin = 2.0 ** (PEAK_SEARCH_CENTS / (CENTS_PER_SEMITONE * SEMITONES_PER_OCTAVE))
        if expected_hz * margin >= self.sample_rate / 2:
            return None
        first, last = int(expected_hz / margin / self.bin_hz), int(expected_hz * margin / self.bin_hz) + 1
        if first >= last:
            return None
        peak = first + int(np.argmax(magnitudes[first:last]))
        if peak <= 0 or peak >= len(magnitudes) - 1:
            return None
        height = float(magnitudes[peak])
        if height < float(magnitudes[peak - 1]) or height < float(magnitudes[peak + 1]) \
                or height < PARTIAL_PROMINENCE * self.noise_floor:
            return None
        return height, _interpolated_peak(magnitudes, peak) * self.bin_hz

    def partial_height(self, expected_hz: float) -> float:
        peak = self.partial_peak(expected_hz)
        return 0.0 if peak is None else peak[0]


def _settle_octave(spectrum: Spectrum, coarse_hz: float) -> float:
    """The coarse pitch, or the octave below or above it when the partials say so: a pitch an octave lower has peaks
    at the odd multiples of its own frequency (half, 1.5 and 2.5 times the coarse one) that the coarse pitch cannot
    explain; a pitch an octave higher leaves the odd partials of the coarse one empty, which only says something while
    they would stand out of the noise (in the tail of a note the weaker odd partials sink first)."""
    partials = [spectrum.partial_height(coarse_hz * order) for order in range(1, PARTIAL_COUNT + 1)]
    strongest = max(partials, default=0.0)
    if strongest <= 0.0:
        return coarse_hz
    lower = coarse_hz / 2
    if lower >= MIN_FUNDAMENTAL_HZ:
        odd_halves = [spectrum.partial_height(lower * order) for order in (1, 3, 5, 7)]
        present = sum(height >= PRESENT_PARTIAL_RATIO * strongest for height in odd_halves)
        if present >= ODD_HALF_PARTIALS_FOR_LOWER_OCTAVE:
            return lower
    evens = [partials[1], partials[3]] + [spectrum.partial_height(coarse_hz * order) for order in (6, 8)]
    odds = [partials[0], partials[2]] + [spectrum.partial_height(coarse_hz * order) for order in (5, 7)]
    odd_threshold = ODD_PARTIAL_RATIO_FOR_HIGHER_OCTAVE * max(evens)
    if odd_threshold >= PARTIAL_PROMINENCE * spectrum.noise_floor and max(odds) < odd_threshold:
        return coarse_hz * 2
    return coarse_hz


@lru_cache(maxsize=8)
def _hann(length: int) -> np.ndarray:
    return np.hanning(length)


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


def coarse_period_hz(window: np.ndarray, sample_rate: int) -> tuple[float, float] | None:
    """The pitch found by the periodicity of the window and how clear it is (McLeod's normalized square difference
    function, 0 to 1), or None when no lag in range has a peak. The autocorrelation comes from an FFT."""
    count = len(window)
    max_lag = min(int(sample_rate / COARSE_MIN_HZ), count // 2)
    min_lag = max(2, int(sample_rate / COARSE_MAX_HZ))
    if max_lag <= min_lag + 2:
        return None
    centered = window.astype(np.float64) - float(np.mean(window))
    spectrum = np.fft.rfft(centered, n=1 << math.ceil(math.log2(count + max_lag)))
    correlation = np.fft.irfft(spectrum * np.conj(spectrum))[:max_lag + 1]
    energy = np.concatenate(([0.0], np.cumsum(np.square(centered))))
    lags = np.arange(max_lag + 1)
    norm = energy[count - lags] + (energy[count] - energy[lags])
    nsdf = np.divide(2.0 * correlation, norm, out=np.zeros(max_lag + 1), where=norm > 0.0)
    peaks = _nsdf_peaks(nsdf, min_lag)
    if not peaks:
        return None
    highest = max(nsdf[lag] for lag in peaks)
    lag = next(lag for lag in peaks if nsdf[lag] >= NSDF_PEAK_RATIO * highest)
    offset = _lag_offset(nsdf, lag)
    return sample_rate / (lag + offset), float(nsdf[lag])


def _nsdf_peaks(nsdf: np.ndarray, min_lag: int) -> list[int]:
    """The highest lag of each stretch where the NSDF is positive after its first dip below zero (the stretch around
    lag 0 is the signal matching itself and says nothing)."""
    negative = np.flatnonzero(nsdf[min_lag:] < 0.0)
    if len(negative) == 0:
        return []
    start = min_lag + int(negative[0])
    positive = np.concatenate(([False], nsdf[start:] > 0.0, [False])).astype(np.int8)
    edges = np.flatnonzero(np.diff(positive))
    return [start + int(first) + int(np.argmax(nsdf[start + first:start + last]))
            for first, last in zip(edges[0::2], edges[1::2], strict=True)]


def _lag_offset(nsdf: np.ndarray, lag: int) -> float:
    if lag <= 0 or lag >= len(nsdf) - 1:
        return 0.0
    left, center, right = nsdf[lag - 1], nsdf[lag], nsdf[lag + 1]
    curvature = left - 2.0 * center + right
    if curvature >= 0.0:
        return 0.0
    return max(-0.5, min(0.5, 0.5 * (left - right) / curvature))


class PitchDetector:
    """Pitch of a mono audio window (the latest `ANALYSIS_SECONDS`). It analyzes the shortest of `ANALYSIS_STAGES`
    that suits the last pitch it heard, so a high note answers fast and a low one gets its cycles; SwiftF0 is loaded
    the first time the periodicity is not clear (a single ONNX Runtime thread: the tuner must not take CPU from
    playback). Without stages (`is_staged` False, for a voice, where SwiftF0 is the better judge and the window must be
    the whole one) SwiftF0 gives the coarse pitch of the whole window every time."""

    def __init__(self, is_staged: bool = True) -> None:
        self._is_staged = is_staged
        self._model = None
        self._stage = 0
        self._swift_skips = 0

    def detect(self, window: np.ndarray, sample_rate: int, reference_hz: float = STANDARD_REFERENCE_HZ
               ) -> PitchReading | None:
        """The window's reading, or None if it is silence or has no pitched sound."""
        last_stage = len(ANALYSIS_STAGES) - 1
        stage = self._stage if self._is_staged else last_stage
        while stage <= last_stage:
            seconds, lowest_hz = ANALYSIS_STAGES[stage]
            window_stage = window[-int(seconds * sample_rate):]
            reading, is_decided = self._read_stage(window_stage, sample_rate, reference_hz, stage == last_stage)
            if not is_decided:
                stage = last_stage
            elif reading is not None and reading.frequency_hz < lowest_hz:
                stage += 1
            else:
                self._stage = 0 if reading is None else self._stage_for(reading.frequency_hz)
                return reading
        self._stage = 0
        return None

    @staticmethod
    def _stage_for(frequency_hz: float) -> int:
        return next(stage for stage, (_, lowest_hz) in enumerate(ANALYSIS_STAGES) if frequency_hz >= lowest_hz)

    def _read_stage(self, window: np.ndarray, sample_rate: int, reference_hz: float, is_last: bool
                    ) -> tuple[PitchReading | None, bool]:
        """The reading of one stage and whether the stage could decide: a quiet window is decided (nothing), a pitch
        that is not clear is left to the last stage, and the last stage always decides (SwiftF0 has the last word)."""
        level = level_db(window)
        if level < MIN_LEVEL_DB:
            return None, True
        coarse = coarse_period_hz(window, sample_rate) if self._is_staged else None
        if coarse is not None and coarse[1] >= MIN_CLARITY:
            coarse_hz = coarse[0]
        elif is_last:
            coarse_hz = self._ask_swift(window, sample_rate)
        else:
            return None, False
        frequency = None if coarse_hz is None else measure_fundamental(window, sample_rate, coarse_hz)
        if frequency is None:
            return None, is_last
        note, cents = nearest_note(frequency, reference_hz)
        return PitchReading(note, cents, frequency, level), True

    def _ask_swift(self, window: np.ndarray, sample_rate: int) -> float | None:
        if self._swift_skips > 0:
            self._swift_skips -= 1
            return None
        coarse_hz = self._swift_frequency(window, sample_rate)
        if coarse_hz is None and self._is_staged:
            self._swift_skips = SWIFT_SKIPS_AFTER_NOTHING
        return coarse_hz

    def _swift_frequency(self, window: np.ndarray, sample_rate: int) -> float | None:
        if self._model is None:
            from swift_f0 import SwiftF0
            self._model = SwiftF0(threads=1, spin=False)
        result = self._model.detect(window, sample_rate)
        is_voiced = (result.confidence >= MIN_CONFIDENCE) & (result.pitch_hz > 0)
        if not np.any(is_voiced):
            return None
        return float(np.median(result.pitch_hz[is_voiced]))


class SampleRing:
    """The latest seconds of the microphone in a fixed array: the audio thread appends blocks, the interface thread
    reads the latest samples, neither copies more than it needs."""

    def __init__(self) -> None:
        self.sample_rate = 0
        self._samples = np.zeros(0, dtype=np.float32)
        self._filled = 0
        self._write = 0
        self._lock = threading.Lock()

    def append(self, block: np.ndarray, sample_rate: int) -> None:
        with self._lock:
            if sample_rate != self.sample_rate:
                self.sample_rate = sample_rate
                self._samples = np.zeros(int(RING_SECONDS * sample_rate), dtype=np.float32)
                self._filled = self._write = 0
            capacity = len(self._samples)
            block = block[-capacity:]
            end = self._write + len(block)
            if end <= capacity:
                self._samples[self._write:end] = block
            else:
                split = capacity - self._write
                self._samples[self._write:] = block[:split]
                self._samples[:end - capacity] = block[split:]
            self._write = end % capacity
            self._filled = min(capacity, self._filled + len(block))

    def latest(self, seconds: float) -> tuple[np.ndarray, int] | None:
        """The last `seconds` of audio and its sample rate, or None while there is not that much yet."""
        with self._lock:
            count = int(seconds * self.sample_rate)
            if self.sample_rate == 0 or self._filled < count:
                return None
            start = self._write - count
            if start >= 0:
                return self._samples[start:self._write].copy(), self.sample_rate
            return np.concatenate((self._samples[start:], self._samples[:self._write])), self.sample_rate

    def clear(self) -> None:
        with self._lock:
            self._filled = self._write = 0


@dataclass(frozen=True, slots=True)
class TunerState:
    """What the tuner shows: the note (MIDI), the averaged deviation for the needle, the whole cents for the number
    and the averaged frequency."""

    midi_note: int
    cents: float
    shown_cents: int
    frequency_hz: float


class PitchTracker:
    """Turns the stream of readings (a frequency or None, one every `READING_INTERVAL_SECONDS`) into a steady state:
    the note changes only when another one comes in `NOTE_CHANGE_READINGS` readings in a row and clearly past the
    boundary, the needle is a trimmed average of the latest readings of that note and a short gap keeps what is shown.
    With target notes (the open strings) the note is the nearest of them."""

    def __init__(self, reference_hz: float = STANDARD_REFERENCE_HZ, targets: tuple[int, ...] = ()) -> None:
        self.reference_hz = reference_hz
        self.targets = targets
        self.state: TunerState | None = None
        self._note: int | None = None
        self._history: deque[float] = deque(maxlen=SMOOTHING_READINGS)
        self._candidate: int | None = None
        self._candidate_readings = 0
        self._empty_readings = 0

    def configure(self, reference_hz: float, targets: tuple[int, ...]) -> None:
        """A new reference or other strings: what was being shown no longer applies."""
        if (reference_hz, targets) != (self.reference_hz, self.targets):
            self.reference_hz, self.targets = reference_hz, targets
            self.reset()

    def reset(self) -> None:
        self.state = None
        self._note = None
        self._history.clear()
        self._candidate = None
        self._candidate_readings = 0
        self._empty_readings = 0

    def update(self, frequency_hz: float | None) -> TunerState | None:
        if frequency_hz is None or frequency_hz <= 0.0:
            self._candidate, self._candidate_readings = None, 0
            self._empty_readings += 1
            if self._empty_readings >= EMPTY_READINGS_TO_CLEAR:
                self.reset()
            return self.state
        self._empty_readings = 0
        midi = frequency_to_midi(frequency_hz, self.reference_hz)
        nearest = self._nearest(midi)
        if self._note is not None and self._is_held(self._note, midi, nearest):
            self._candidate, self._candidate_readings = None, 0
            self._append_following(midi)
        elif not self._confirm(midi, nearest):
            return self.state
        else:
            self._history.clear()
            self._history.append(midi)
        self.state = self._current_state()
        return self.state

    def _append_following(self, midi: float) -> None:
        """Adds a reading to the average, which starts over from the latest ones when they have all moved away from
        the older ones the same way (a peg is being turned: the needle must follow it, not lag behind its average)."""
        self._history.append(midi)
        older = list(self._history)[:-FOLLOW_READINGS]
        if len(older) < FOLLOW_READINGS:
            return
        average = sum(older) / len(older)
        newest = list(self._history)[-FOLLOW_READINGS:]
        limit = FOLLOW_CENTS / CENTS_PER_SEMITONE
        if all(value - average > limit for value in newest) or all(average - value > limit for value in newest):
            self._history.clear()
            self._history.extend(newest)

    def _nearest(self, midi: float) -> int:
        if self.targets:
            return min(self.targets, key=lambda candidate: abs(midi - candidate))
        return round(midi)

    @staticmethod
    def _is_held(note: int, midi: float, nearest: int) -> bool:
        """Whether a reading still belongs to `note`: it is the nearest, or not clearly nearer to another one."""
        return nearest == note or abs(midi - note) - abs(midi - nearest) < NOTE_HYSTERESIS_SEMITONES

    def _confirm(self, midi: float, nearest: int) -> bool:
        """Whether the candidate note has now come in enough readings in a row to be shown (the first note after a
        silence too); if so it becomes the note."""
        if self._candidate is not None and self._is_held(self._candidate, midi, nearest):
            self._candidate_readings += 1
        else:
            self._candidate, self._candidate_readings = nearest, 1
        note = self._candidate
        is_octave = self._note is not None and note != self._note and (note - self._note) % SEMITONES_PER_OCTAVE == 0
        if self._candidate_readings < (OCTAVE_CHANGE_READINGS if is_octave else NOTE_CHANGE_READINGS):
            return False
        self._note = note
        self._candidate, self._candidate_readings = None, 0
        return True

    def _current_state(self) -> TunerState:
        values = sorted(self._history)
        if len(values) >= 3:
            values = values[1:-1]
        midi = sum(values) / len(values)
        cents = (midi - self._note) * CENTS_PER_SEMITONE
        shown = round(cents)
        if self.state is not None and self.state.midi_note == self._note \
                and abs(cents - self.state.shown_cents) < DISPLAY_CENTS_HYSTERESIS:
            shown = self.state.shown_cents
        return TunerState(self._note, cents, shown, midi_to_frequency(midi, self.reference_hz))
