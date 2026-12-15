"""Evaluation with the microphone, without Qt: the pitch that is sung or played, in the work's time and with
the latency compensated.

The analyzer receives the microphone's blocks (`AudioInput`) and every `HOP_SECONDS` measures the pitch of the last
window with the tuner (`tuning.PitchDetector`, without duplicating it).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from zapada.audio import tuning

# How often the pitch is measured (s); with 1024-sample blocks about 15 readings per second come out, which follow a
# vibrato (5 to 7 Hz) and cost about 7 % of a core.
HOP_SECONDS = 0.05
# Within this distance of the note (cents) the sung pitch counts as right.
TOLERANCE_CENTS = 50.0


@dataclass(frozen=True, slots=True)
class SungPitch:
    """A microphone reading: the instant (on the timeline the analyzer used, already without the latency) and the MIDI
    pitch with decimals (NaN if there is no pitched sound)."""

    time: float
    midi: float
    level_db: float = -math.inf

    @property
    def is_voiced(self) -> bool:
        return not math.isnan(self.midi)


class PitchAnalyzer:
    """Turns the microphone's blocks into pitch readings. `push` receives the block and the instant of its end on the
    caller's timeline; the reading is placed at the center of the window minus the calibrated latency, which is when
    it was sung. One analyzer per stream: it is not thread-safe."""

    def __init__(self, detector: tuning.PitchDetector | None = None, latency_seconds: float = 0.0,
                 reference_hz: float = tuning.STANDARD_REFERENCE_HZ) -> None:
        self.detector = detector or tuning.PitchDetector(is_staged=False)
        self.latency_seconds = latency_seconds
        self.reference_hz = reference_hz
        self._window = np.zeros(0, dtype=np.float32)
        self._sample_rate = 0
        self._frames_since_reading = 0

    def push(self, block: np.ndarray, sample_rate: int, end_time: float) -> SungPitch | None:
        """Adds a block; returns a reading when a step has passed and there is a whole window, otherwise None."""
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
        reading = self.detector.detect(self._window, sample_rate, self.reference_hz)
        if reading is None:
            return SungPitch(time, math.nan, tuning.level_db(self._window))
        return SungPitch(time, tuning.frequency_to_midi(reading.frequency_hz, self.reference_hz), reading.level_db)
