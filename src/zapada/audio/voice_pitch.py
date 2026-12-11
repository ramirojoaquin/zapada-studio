"""Evaluation with the microphone (COMP-05), without Qt: the pitch that is sung or played, in the work's time and with
the latency compensated, the deviation in cents against the part's note and the match that advances wait mode.

The analyzer receives the microphone's blocks (`AudioInput`) and every `HOP_SECONDS` measures the pitch of the last
window with the tuner (`tuning.PitchDetector`, without duplicating it). The note is compared regardless of octave: a
man's voice sings a woman's melody an octave down and it is still the same melody.
"""
from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from zapada.audio import tuning

# How often the pitch is measured (s); with 1024-sample blocks about 15 readings per second come out, which follow a
# vibrato (5 to 7 Hz) and cost about 7 % of a core.
HOP_SECONDS = 0.05
# Within this distance of the note (cents) the sung pitch counts as right.
TOLERANCE_CENTS = 50.0
# Consecutive readings (with the median within the tolerance) to count a note as sung: 0.15 s.
HOLD_READINGS = 3
# Maximum spread (cents) of those readings to count them as one sustained note and not as a glide.
HOLD_SPREAD_CENTS = 120.0
# A note already given does not count again until the sound changes by more than this (cents) or there is a silence.
RELEASE_CENTS = 100.0
# Consecutive readings without pitch that count as silence: a single one (the detector hesitates with a pure sine or a
# low note) neither cuts a sustained note nor adds an extra error.
SILENCE_READINGS = 2
CENTS_PER_OCTAVE = 1200.0
# Acoustic piano (experimental): a partial counts if its peak exceeds its band's median by this many times, and how many
# consecutive readings are needed to count it as played.
PRESENCE_RATIO = 6.0
PRESENCE_READINGS = 2
PRESENCE_SEARCH_CENTS = 35.0
PRESENCE_BAND_RATIO = 1.5


@dataclass(frozen=True, slots=True)
class SungPitch:
    """A microphone reading: the instant (on the timeline the analyzer used, already without the latency), the MIDI
    pitch with decimals (NaN if there is no pitched sound) and the notes present if the piano's per-block detection was
    requested."""

    time: float
    midi: float
    level_db: float = -math.inf
    present: frozenset[int] = field(default_factory=frozenset)

    @property
    def is_voiced(self) -> bool:
        return not math.isnan(self.midi)


def deviation_cents(sung_midi: float, target_midi: float, is_octave_free: bool = True) -> float:
    """How many cents the sung pitch is above (positive) the note. Without octave: the distance to the note's nearest
    equivalent, from -600 to +600."""
    cents = (sung_midi - target_midi) * tuning.CENTS_PER_SEMITONE
    if not is_octave_free:
        return cents
    return (cents + CENTS_PER_OCTAVE / 2) % CENTS_PER_OCTAVE - CENTS_PER_OCTAVE / 2


class PitchAnalyzer:
    """Turns the microphone's blocks into pitch readings. `push` receives the block and the instant of its end on the
    caller's timeline; the reading is placed at the center of the window minus the calibrated latency, which is when
    it was sung. One analyzer per stream: it is not thread-safe."""

    def __init__(self, detector: tuning.PitchDetector | None = None, latency_seconds: float = 0.0,
                 reference_hz: float = tuning.STANDARD_REFERENCE_HZ) -> None:
        self.detector = detector or tuning.PitchDetector()
        self.latency_seconds = latency_seconds
        self.reference_hz = reference_hz
        self._window = np.zeros(0, dtype=np.float32)
        self._sample_rate = 0
        self._frames_since_reading = 0

    def push(self, block: np.ndarray, sample_rate: int, end_time: float,
             candidates: Sequence[int] = ()) -> SungPitch | None:
        """Adds a block; returns a reading when a step has passed and there is a whole window, otherwise None. With
        `candidates` (MIDI notes) it detects which ones sound per block instead of measuring a single pitch."""
        if sample_rate != self._sample_rate:
            self._sample_rate = sample_rate
            self._window = np.zeros(0, dtype=np.float32)
            self._frames_since_reading = 0
        size = int(tuning.ANALYSIS_SECONDS * sample_rate)
        self._window = np.concatenate([self._window, block])[-size:]
        self._frames_since_reading += len(block)
        if len(self._window) < size or self._frames_since_reading < HOP_SECONDS * sample_rate:
            return None
        self._frames_since_reading = 0
        time = end_time - tuning.ANALYSIS_SECONDS / 2 - self.latency_seconds
        if candidates:
            return SungPitch(time, math.nan, tuning.level_db(self._window),
                             detect_present_notes(self._window, sample_rate, candidates, self.reference_hz))
        reading = self.detector.detect(self._window, sample_rate, self.reference_hz)
        if reading is None:
            return SungPitch(time, math.nan, tuning.level_db(self._window))
        return SungPitch(time, tuning.frequency_to_midi(reading.frequency_hz, self.reference_hz), reading.level_db)


def detect_present_notes(window: np.ndarray, sample_rate: int, candidates: Iterable[int],
                         reference_hz: float = tuning.STANDARD_REFERENCE_HZ) -> frozenset[int]:
    """Of the given MIDI notes, those that sound in the window (acoustic piano, experimental): the spectrum's peak at
    the note's frequency has to exceed `PRESENCE_RATIO` times the median of its band. A harmonic of another note can be
    mistaken for a candidate, which is why only the expected notes are looked at."""
    if tuning.level_db(window) < tuning.MIN_LEVEL_DB:
        return frozenset()
    length = len(window)
    spectrum = np.abs(np.fft.rfft(window * np.hanning(length), n=tuning.padded_length(length)))
    bin_hz = sample_rate / ((len(spectrum) - 1) * 2)
    margin = 2.0 ** (PRESENCE_SEARCH_CENTS / CENTS_PER_OCTAVE)
    present = set()
    for note in candidates:
        frequency = tuning.midi_to_frequency(note, reference_hz)
        if frequency * PRESENCE_BAND_RATIO >= sample_rate / 2:
            continue
        peak = spectrum[int(frequency / margin / bin_hz):int(frequency * margin / bin_hz) + 1]
        band = spectrum[int(frequency / PRESENCE_BAND_RATIO / bin_hz):int(frequency * PRESENCE_BAND_RATIO / bin_hz) + 1]
        if len(peak) and len(band) and float(peak.max()) >= PRESENCE_RATIO * max(float(np.median(band)), 1e-12):
            present.add(note)
    return frozenset(present)


class MatchKind(Enum):
    NONE = "none"
    HIT = "hit"
    WRONG = "wrong"


@dataclass(frozen=True, slots=True)
class Match:
    """What the last reading did: nothing, it hit an expected note (`note`) or held another one that was not
    expected."""

    kind: MatchKind
    note: int | None = None
    cents: float = 0.0


NO_MATCH = Match(MatchKind.NONE)


class SungNoteMatcher:
    """Advances wait mode with a single-voice melody: an expected note is hit when the last `HOLD_READINGS` readings,
    with their median within `tolerance_cents` of it, are held. A note that already gave a result does not count again
    until the sound shifts or there is a silence (a long note adds neither hits nor extra errors); a silence
    (`SILENCE_READINGS` consecutive readings without pitch) resets everything."""

    def __init__(self, tolerance_cents: float = TOLERANCE_CENTS, is_octave_free: bool = True) -> None:
        self.tolerance_cents = tolerance_cents
        self.is_octave_free = is_octave_free
        self._recent: deque[float] = deque(maxlen=HOLD_READINGS)
        self._latched: float | None = None
        self._unvoiced_run = 0

    def reset(self) -> None:
        self._recent.clear()
        self._latched = None
        self._unvoiced_run = 0

    def update(self, sung: SungPitch, expected: Iterable[int]) -> Match:
        if not sung.is_voiced:
            self._unvoiced_run += 1
            if self._unvoiced_run >= SILENCE_READINGS:
                self.reset()
            return NO_MATCH
        self._unvoiced_run = 0
        self._recent.append(sung.midi)
        if len(self._recent) < HOLD_READINGS:
            return NO_MATCH
        if (max(self._recent) - min(self._recent)) * tuning.CENTS_PER_SEMITONE > HOLD_SPREAD_CENTS:
            return NO_MATCH
        held = float(np.median(self._recent))
        if self._latched is not None:
            if abs(deviation_cents(held, self._latched, self.is_octave_free)) <= RELEASE_CENTS:
                return NO_MATCH
            self._latched = None
        candidates = tuple(expected)
        if not candidates:
            return NO_MATCH
        best = min(candidates, key=lambda note: abs(deviation_cents(held, note, self.is_octave_free)))
        cents = deviation_cents(held, best, self.is_octave_free)
        self._latched = held
        if abs(cents) <= self.tolerance_cents:
            return Match(MatchKind.HIT, best, cents)
        return Match(MatchKind.WRONG, round(held), cents)


class PresenceMatcher:
    """The same for the acoustic piano: an expected note counts as played when it appears in `PRESENCE_READINGS`
    consecutive readings; it stops counting when it disappears (the key is released or the sound dies)."""

    def __init__(self) -> None:
        self._streaks: dict[int, int] = {}
        self._done: set[int] = set()

    def reset(self) -> None:
        self._streaks.clear()
        self._done.clear()

    def update(self, sung: SungPitch, expected: Iterable[int]) -> list[int]:
        """The expected notes that were just confirmed."""
        present = sung.present & set(expected)
        self._done &= present
        self._streaks = {note: self._streaks.get(note, 0) + 1 for note in present}
        confirmed = [note for note, count in self._streaks.items()
                     if count >= PRESENCE_READINGS and note not in self._done]
        self._done.update(confirmed)
        return sorted(confirmed)
