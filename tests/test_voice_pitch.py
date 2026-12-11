"""Evaluation with the microphone (COMP-05): generated in-tune and out-of-tune melodies (sine waves and a synthetic
voice with
vibrato) go through the analyzer and are compared with the notes of the part: hits, deviation in cents and latency
compensation. No test opens a real microphone."""
import math
from dataclasses import dataclass

import numpy as np
import pytest

from zapada.audio import tuning
from zapada.audio.audio_input import BLOCK_FRAMES
from zapada.audio.voice_pitch import (
    HOLD_READINGS,
    TOLERANCE_CENTS,
    MatchKind,
    PitchAnalyzer,
    PresenceMatcher,
    SungNoteMatcher,
    SungPitch,
    detect_present_notes,
    deviation_cents,
)

SAMPLE_RATE = 48_000
# The melody: C, E, G, E (MIDI), each note 0.8 s with a 0.2 s silence between one and the next.
PITCHES = np.array([60, 64, 67, 64])
STARTS = np.array([0.5, 1.5, 2.5, 3.5])
ENDS = STARTS + 0.8
TAKE_SECONDS = 4.6
# A note counts as hit when at least this share of its readings is in tune.
HIT_SHARE = 0.5


def sing(offsets_cents, is_voice=False, delay_seconds=0.0) -> np.ndarray:
    """The take as it reaches the microphone: each note with its deviation (cents) and, if `is_voice`, with harmonics, a
    5.5
    Hz vibrato of 30 cents and some noise; `delay_seconds` delays it like the device latency."""
    total = int((TAKE_SECONDS + delay_seconds) * SAMPLE_RATE)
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
    """Passes the take through the analyzer in microphone blocks and returns the times and pitches of the readings."""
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


def evaluate_notes(times: np.ndarray, midis: np.ndarray, starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray,
                   is_octave_free: bool = True) -> list[NoteEvaluation]:
    """Scores a whole take against the notes of the part: a note is hit when at least half of its readings are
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


def test_the_deviation_in_cents_and_the_octave():
    assert deviation_cents(60.5, 60) == pytest.approx(50)
    assert deviation_cents(72.2, 60) == pytest.approx(20)
    assert deviation_cents(47.7, 60) == pytest.approx(-30)
    assert deviation_cents(72.2, 60, is_octave_free=False) == pytest.approx(1220)


def sung(midi: float, time: float = 0.0) -> SungPitch:
    return SungPitch(time, midi)


def feed(matcher: SungNoteMatcher, values, expected):
    return [matcher.update(sung(value), expected) for value in values]


def test_wait_mode_advances_when_holding_the_note_within_50_cents():
    matcher = SungNoteMatcher()
    steps = feed(matcher, [60.2, 60.35, 60.25, 60.3], [60])
    assert [step.kind for step in steps] == [MatchKind.NONE] * (HOLD_READINGS - 1) + [MatchKind.HIT, MatchKind.NONE]
    assert steps[HOLD_READINGS - 1].note == 60


def test_forty_nine_cents_hits_and_fifty_five_does_not():
    assert feed(SungNoteMatcher(), [60.49] * 3, [60])[-1].kind == MatchKind.HIT
    wrong = feed(SungNoteMatcher(), [60.55] * 3, [60])[-1]
    assert wrong.kind == MatchKind.WRONG and wrong.cents == pytest.approx(55)


def test_a_long_note_counts_only_once_and_silence_releases_it():
    matcher = SungNoteMatcher()
    assert sum(step.kind == MatchKind.HIT for step in feed(matcher, [60.1] * 12, [60])) == 1
    matcher.update(SungPitch(0.0, math.nan), [60])
    matcher.update(SungPitch(0.0, math.nan), [60])
    assert feed(matcher, [60.1] * 3, [60])[-1].kind == MatchKind.HIT


def test_a_stray_reading_without_pitch_does_not_cut_a_held_note():
    matcher = SungNoteMatcher()
    nan = SungPitch(0.0, math.nan)
    kinds = [matcher.update(nan if index in (4, 7, 11) else sung(48.7), [60]).kind for index in range(14)]
    assert kinds.count(MatchKind.WRONG) == 1 and kinds.count(MatchKind.HIT) == 0


@pytest.mark.parametrize("frequency", [82.0, 98.0, 110.0])
@pytest.mark.parametrize("is_voice", [False, True])
def test_a_low_note_held_two_seconds_counts_as_a_single_note(frequency, is_voice):
    elapsed = np.arange(int(2.0 * SAMPLE_RATE)) / SAMPLE_RATE
    wave = np.sin(2 * np.pi * frequency * elapsed)
    if is_voice:
        wave = 0.7 * (wave + 0.5 * np.sin(4 * np.pi * frequency * elapsed) + 0.3
                      * np.sin(6 * np.pi * frequency * elapsed))
    pad = np.zeros(int(0.4 * SAMPLE_RATE))
    times, midis = analyze(np.concatenate([pad, 0.25 * wave, pad]).astype(np.float32))
    midi = tuning.frequency_to_midi(frequency)
    expected = round(midi)
    matcher = SungNoteMatcher()
    kinds = [matcher.update(SungPitch(time, float(value)), [expected]).kind
             for time, value in zip(times, midis, strict=True)]
    assert kinds.count(MatchKind.HIT) == 1 and kinds.count(MatchKind.WRONG) == 0
    held = midis[(times > 0.9) & (times < 2.2)]
    assert np.isfinite(held).sum() >= len(held) - 1


def test_a_wrong_note_counts_an_error_and_the_correct_one_afterwards_hits():
    matcher = SungNoteMatcher()
    steps = feed(matcher, [62.0] * 6 + [60.0] * 3, [60])
    assert [step.kind for step in steps if step.kind != MatchKind.NONE] == [MatchKind.WRONG, MatchKind.HIT]


def test_a_slide_does_not_count_and_without_an_expected_note_there_is_no_error():
    assert all(step.kind == MatchKind.NONE for step in feed(SungNoteMatcher(), [58.0, 59.5, 61.0, 62.5], [60]))
    assert all(step.kind == MatchKind.NONE for step in feed(SungNoteMatcher(), [67.0] * 5, []))


def test_the_vibrato_of_a_synthetic_voice_hits_the_note():
    times, midis = analyze(sing([0, 0, 0, 0], is_voice=True))
    matcher = SungNoteMatcher()
    hits = []
    for time, midi in zip(times, midis, strict=True):
        expected = [int(pitch) for start, end, pitch in zip(STARTS, ENDS, PITCHES, strict=True)
                    if start <= time < end]
        match = matcher.update(SungPitch(time, float(midi)), expected)
        if match.kind == MatchKind.HIT:
            hits.append(match.note)
    assert hits == [60, 64, 67, 64]


def piano_chord(notes, seconds=tuning.ANALYSIS_SECONDS) -> np.ndarray:
    elapsed = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    signal = np.zeros(len(elapsed))
    for note in notes:
        frequency = tuning.midi_to_frequency(note)
        signal += sum(amplitude * np.sin(2 * np.pi * frequency * (order + 1) * elapsed)
                      for order, amplitude in enumerate((1.0, 0.5, 0.25)))
    return (0.1 * signal * np.exp(-elapsed * 3)).astype(np.float32)


def test_the_acoustic_piano_detects_the_expected_notes_by_blocks():
    window = piano_chord([60, 64, 67])
    assert detect_present_notes(window, SAMPLE_RATE, [60, 64, 67, 62, 65]) == {60, 64, 67}
    assert detect_present_notes(np.zeros(len(window), dtype=np.float32), SAMPLE_RATE, [60]) == frozenset()


def test_the_acoustic_piano_confirms_with_consecutive_readings():
    matcher = PresenceMatcher()
    reading = SungPitch(0.0, math.nan, present=frozenset({60, 64}))
    assert matcher.update(reading, [60, 64, 67]) == []
    assert matcher.update(reading, [60, 64, 67]) == [60, 64]
    assert matcher.update(reading, [60, 64, 67]) == []
