"""Evaluation with the microphone: generated in-tune and out-of-tune melodies (sine waves and a synthetic
voice with
vibrato) go through the analyzer and are compared with the notes of the part: hits, deviation in cents and latency
compensation. No test opens a real microphone."""
from dataclasses import dataclass

import numpy as np
import pytest

from zapada.audio import tuning
from zapada.audio.audio_input import BLOCK_FRAMES
from zapada.audio.voice_pitch import TOLERANCE_CENTS, PitchAnalyzer

SAMPLE_RATE = 48_000
# The melody: C, E, G, E (MIDI), each note 0.8 s with a 0.2 s silence between one and the next.
PITCHES = np.array([60, 64, 67, 64])
STARTS = np.array([0.5, 1.5, 2.5, 3.5])
ENDS = STARTS + 0.8
PERFORMANCE_SECONDS = 4.6
# A note counts as hit when at least this share of its readings is in tune.
HIT_SHARE = 0.5


def sing(offsets_cents, is_voice=False, delay_seconds=0.0) -> np.ndarray:
    """The performance as it reaches the microphone: each note with its deviation (cents) and, if `is_voice`, with
    harmonics, a 5.5 Hz vibrato of 30 cents and some noise; `delay_seconds` delays it like the device latency."""
    total = int((PERFORMANCE_SECONDS + delay_seconds) * SAMPLE_RATE)
    signal = np.zeros(total, dtype=np.float64)
    generator = np.random.default_rng(7)
    for start, end, pitch, offset in zip(STARTS, ENDS, PITCHES, offsets_cents, strict=True):
        first, last = int((start + delay_seconds) * SAMPLE_RATE), int((end + delay_seconds) * SAMPLE_RATE)
        elapsed = np.arange(last - first) / SAMPLE_RATE
        cents = np.full(len(elapsed), float(offset))
        if is_voice:
            cents += 30.0 * np.sin(2 * np.pi * 5.5 * elapsed)
        frequency = tuning.midi_to_frequency(pitch + cents / 100.0)
        phase = 2 * np.pi * np.cumsum(frequency) / SAMPLE_RATE
        envelope = np.minimum(1.0, np.minimum(elapsed, elapsed[-1] - elapsed) / 0.03)
        partials = (1.0, 0.5, 0.3) if is_voice else (1.0,)
        tone = sum(amplitude * np.sin((order + 1) * phase) for order, amplitude in enumerate(partials))
        signal[first:last] = 0.25 * envelope * tone
    if is_voice:
        signal += generator.normal(0.0, 0.003, total)
    return signal.astype(np.float32)


def analyze(signal: np.ndarray, latency_seconds: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """Passes the performance through the analyzer in microphone blocks and returns the times and pitches of the
    readings."""
    analyzer = PitchAnalyzer(latency_seconds=latency_seconds)
    readings = []
    for first in range(0, len(signal), BLOCK_FRAMES):
        block = signal[first:first + BLOCK_FRAMES]
        reading = analyzer.push(block, SAMPLE_RATE, (first + len(block)) / SAMPLE_RATE)
        if reading is not None:
            readings.append(reading)
    return np.array([item.time for item in readings]), np.array([item.midi for item in readings])


@dataclass(frozen=True, slots=True)
class NoteEvaluation:
    """How a note of the part went: how many readings fell in it, the share in tune, the signed mean deviation
    (cents) of the voiced ones and whether it counts as hit."""

    reading_count: int
    in_tune_share: float
    mean_cents: float
    is_hit: bool


def deviation_cents(sung_midi: float, target_midi: float, is_octave_free: bool = True) -> float:
    """Cents the sung pitch is above the note; without octave, the distance to its nearest equivalent."""
    cents = (sung_midi - target_midi) * tuning.CENTS_PER_SEMITONE
    return cents if not is_octave_free else (cents + 600.0) % 1200.0 - 600.0


def evaluate_notes(times: np.ndarray, midis: np.ndarray, starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray,
                   is_octave_free: bool = True) -> list[NoteEvaluation]:
    """Scores a whole performance against the notes of the part: a note is hit when at least half of its readings are
    within the tolerance."""
    results = []
    for start, end, pitch in zip(starts, ends, pitches, strict=True):
        values = midis[(times >= start) & (times < end)]
        voiced = values[~np.isnan(values)]
        if not len(voiced):
            results.append(NoteEvaluation(len(values), 0.0, 0.0, False))
            continue
        cents = np.array([deviation_cents(float(value), float(pitch), is_octave_free) for value in voiced])
        share = float(np.count_nonzero(np.abs(cents) <= TOLERANCE_CENTS)) / len(values)
        results.append(NoteEvaluation(len(values), share, float(cents.mean()), share >= HIT_SHARE))
    return results


@pytest.mark.parametrize("is_voice", [False, True])
def test_an_in_tune_melody_hits_all_the_notes(is_voice):
    times, midis = analyze(sing([0, 0, 0, 0], is_voice))
    results = evaluate_notes(times, midis, STARTS + 0.1, ENDS - 0.1, PITCHES)
    assert [result.is_hit for result in results] == [True] * 4
    assert all(abs(result.mean_cents) < (12 if is_voice else 4) for result in results)
    assert all(result.in_tune_share > 0.9 for result in results)


@pytest.mark.parametrize("is_voice", [False, True])
def test_an_out_of_tune_melody_marks_the_deviation_in_cents(is_voice):
    times, midis = analyze(sing([0, 80, -120, 20], is_voice))
    results = evaluate_notes(times, midis, STARTS + 0.1, ENDS - 0.1, PITCHES)
    assert [result.is_hit for result in results] == [True, False, False, True]
    assert results[1].mean_cents == pytest.approx(80, abs=12)
    assert results[2].mean_cents == pytest.approx(-120, abs=12)
    assert results[1].in_tune_share < 0.1 and results[2].in_tune_share < 0.1


def test_an_octave_lower_is_still_the_same_melody():
    times, midis = analyze(sing([0, 0, 0, 0]))
    octave_up = PITCHES + 12
    assert all(result.is_hit for result in evaluate_notes(times, midis, STARTS + 0.1, ENDS - 0.1, octave_up))
    strict = evaluate_notes(times, midis, STARTS + 0.1, ENDS - 0.1, octave_up, is_octave_free=False)
    assert not any(result.is_hit for result in strict)


def test_silence_has_no_pitch_and_does_not_count_as_a_note():
    times, midis = analyze(sing([0, 0, 0, 0]))
    silent = (times > 0.0) & (times < 0.3)
    assert silent.any() and np.isnan(midis[silent]).all()


def test_the_calibrated_latency_places_the_reading_when_it_was_sung():
    latency = 0.12
    signal = sing([0, 0, 0, 0], delay_seconds=latency)

    def first_time_on_second_note(times, midis):
        near = np.abs(midis - PITCHES[1]) < 0.5
        return float(times[near & (times > STARTS[1] - 0.3)][0])

    compensated = first_time_on_second_note(*analyze(signal, latency))
    uncompensated = first_time_on_second_note(*analyze(signal, 0.0))
    assert compensated == pytest.approx(STARTS[1], abs=0.08)
    assert uncompensated - compensated == pytest.approx(latency, abs=0.01)
    results = evaluate_notes(*analyze(signal, latency), STARTS + 0.1, ENDS - 0.1, PITCHES)
    assert all(result.is_hit for result in results)
