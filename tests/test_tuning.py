"""The tuner's pitch with synthetic signals: the octave of a tone whose fundamental is weak, the partial that is
measured on a string with inharmonicity, the noise of a note's tail, and the tracker that turns the readings into a
note and a needle that hold still."""
from __future__ import annotations

import math

import numpy as np
import pytest

from zapada.audio import tuning

SAMPLE_RATE = 48_000
WINDOW_FRAMES = int(tuning.ANALYSIS_SECONDS * SAMPLE_RATE)
E2_HZ = 82.41


def cents_between(frequency_hz: float, reference_hz: float) -> float:
    return 1200.0 * math.log2(frequency_hz / reference_hz)


def string_tone(fundamental_hz: float, amplitudes: list[float], inharmonicity: float = 0.0,
                seconds: float = tuning.ANALYSIS_SECONDS, decay_per_second: float = 0.0,
                noise_level: float = 0.0, seed: int = 0) -> np.ndarray:
    """Partials at `order * f0 * sqrt(1 + B order²)`, like a stiff string, with random phases."""
    rng = np.random.default_rng(seed)
    time = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    tone = np.zeros_like(time)
    for order, amplitude in enumerate(amplitudes, start=1):
        frequency = order * fundamental_hz * math.sqrt(1 + inharmonicity * order * order)
        decay = np.exp(-decay_per_second * (0.5 + 0.5 * order) * time)
        tone += amplitude * decay * np.sin(2 * np.pi * frequency * time + rng.uniform(0, 2 * np.pi))
    tone *= 0.3 / np.max(np.abs(tone))
    tone += noise_level * rng.standard_normal(len(time))
    return tone.astype(np.float32)


def readings_of(signal: np.ndarray, reference_hz: float = 440.0) -> list[tuning.PitchReading | None]:
    """What the tuner reads from a stream: the latest window every `READING_INTERVAL_SECONDS`."""
    detector = tuning.PitchDetector()
    step = int(tuning.READING_INTERVAL_SECONDS * SAMPLE_RATE)
    return [detector.detect(signal[end - WINDOW_FRAMES:end], SAMPLE_RATE, reference_hz)
            for end in range(WINDOW_FRAMES, len(signal) + 1, step)]


def tracked(readings: list[tuning.PitchReading | None]) -> list[tuning.TunerState | None]:
    tracker = tuning.PitchTracker(440.0)
    return [tracker.update(None if reading is None else reading.frequency_hz) for reading in readings]


def test_a_coarse_pitch_an_octave_high_is_brought_down_when_the_fundamental_is_missing():
    """A low string through a small microphone: the fundamental barely there, the 2nd partial the strongest. A
    coarse pitch on the 2nd partial must not be refined as it is, an octave too high."""
    window = string_tone(E2_HZ, [0.01, 1.0, 0.9, 0.6, 0.5, 0.4, 0.3, 0.2])
    measured = tuning.measure_fundamental(window, SAMPLE_RATE, 2 * E2_HZ)
    assert measured is not None and abs(cents_between(measured, E2_HZ)) < 1.0


def test_a_coarse_pitch_an_octave_low_is_brought_up():
    time = np.arange(WINDOW_FRAMES) / SAMPLE_RATE
    window = (0.3 * np.sin(2 * np.pi * 220.0 * time) + 0.1 * np.sin(2 * np.pi * 440.0 * time)).astype(np.float32)
    measured = tuning.measure_fundamental(window, SAMPLE_RATE, 110.0)
    assert measured is not None and abs(cents_between(measured, 220.0)) < 1.0


def test_another_string_ringing_does_not_pull_the_octave_down():
    """An A string with the low E ringing softly: the E's 2nd partial sits at 1.5 times the A, a single odd half that
    must not make the A an octave lower."""
    window = string_tone(110.0, [0.4, 1.0, 0.8, 0.5]) + 0.3 * string_tone(E2_HZ, [0.4, 1.0, 0.8, 0.5], seed=1)
    measured = tuning.measure_fundamental(window, SAMPLE_RATE, 110.0)
    assert measured is not None and abs(cents_between(measured, 110.0)) < 1.0


def test_on_a_stiff_string_the_fundamental_is_measured_not_the_strongest_partial():
    """With inharmonicity each partial divided by its order gives a slightly different pitch; measuring the
    strongest one made the reading move as the partials decay at different rates."""
    inharmonicity = 5e-4
    window = string_tone(E2_HZ, [0.3, 1.0, 0.7, 0.4], inharmonicity=inharmonicity)
    measured = tuning.measure_fundamental(window, SAMPLE_RATE, E2_HZ)
    fundamental = E2_HZ * math.sqrt(1 + inharmonicity)
    assert measured is not None and abs(cents_between(measured, fundamental)) < 0.3


def test_noise_alone_gives_no_fundamental():
    noise = (0.01 * np.random.default_rng(3).standard_normal(WINDOW_FRAMES)).astype(np.float32)
    assert tuning.measure_fundamental(noise, SAMPLE_RATE, E2_HZ) is None


@pytest.mark.parametrize("fundamental_hz", [82.41, 110.0, 146.83, 196.0, 246.94, 329.63, 440.0])
def test_a_decaying_string_reads_its_note_within_one_cent_from_attack_to_silence(fundamental_hz):
    """A plucked string (inharmonic, partials decaying at different rates) fading into room noise: the tuner shows
    only its note, within a cent while it rings and 1.5 in the noisy tail, where the raw readings
    jump to notes 4 octaves away."""
    inharmonicity = 2e-4
    signal = string_tone(fundamental_hz * 2 ** (-7 / 1200), [0.2, 1.0, 0.9, 0.6, 0.5, 0.4, 0.3, 0.2],
                         inharmonicity=inharmonicity, seconds=6.0, decay_per_second=1.0, noise_level=3e-3)
    states = tracked(readings_of(signal))
    fundamental = fundamental_hz * 2 ** (-7 / 1200) * math.sqrt(1 + inharmonicity)
    expected_note, _ = tuning.nearest_note(fundamental)
    shown = [state for state in states if state is not None]
    ringing = [state for state in states[:int(2.0 / tuning.READING_INTERVAL_SECONDS)] if state is not None]
    assert len(shown) > 60
    assert {state.midi_note for state in shown} == {expected_note}
    assert max(abs(cents_between(state.frequency_hz, fundamental)) for state in ringing) < 1.0
    assert max(abs(cents_between(state.frequency_hz, fundamental)) for state in shown) < 1.5


def test_a_missing_fundamental_never_shows_the_octave():
    signal = string_tone(E2_HZ, [0.01, 1.0, 0.9, 0.6, 0.5, 0.4, 0.3, 0.2], seconds=5.0, decay_per_second=1.0,
                         noise_level=3e-3)
    states = [state for state in tracked(readings_of(signal)) if state is not None]
    assert states and {tuning.note_name(state.midi_note) for state in states} == {"E2"}


def feed(tracker: tuning.PitchTracker, midi_values: list[float | None]) -> list[tuning.TunerState | None]:
    return [tracker.update(None if midi is None else tuning.midi_to_frequency(midi)) for midi in midi_values]


def test_the_tracker_holds_the_note_at_the_boundary_between_two_notes():
    tracker = tuning.PitchTracker()
    states = feed(tracker, [69.49, 69.51] * 10)
    assert {state.midi_note for state in states if state is not None} == {69}
    assert states[-1].cents == pytest.approx(50.0, abs=1.0)


def test_the_tracker_ignores_a_stray_reading_and_changes_note_after_two_in_a_row():
    tracker = tuning.PitchTracker()
    feed(tracker, [69.0] * 5)
    assert feed(tracker, [76.0])[-1].midi_note == 69
    assert feed(tracker, [69.0, 72.0])[-1].midi_note == 69
    assert feed(tracker, [72.0])[-1].midi_note == 72


def test_the_needle_follows_a_peg_being_turned_instead_of_lagging_behind_its_average():
    tracker = tuning.PitchTracker()
    feed(tracker, [69.0] * tuning.SMOOTHING_READINGS)
    states = feed(tracker, [69.12] * tuning.FOLLOW_READINGS)
    assert states[-1].cents == pytest.approx(12.0, abs=0.5)
    assert feed(tracker, [69.12])[-1].cents == pytest.approx(12.0, abs=0.5)


def test_the_same_note_an_octave_away_needs_half_a_second():
    tracker = tuning.PitchTracker()
    feed(tracker, [40.0] * 5)
    states = feed(tracker, [52.0] * tuning.OCTAVE_CHANGE_READINGS)
    assert [state.midi_note for state in states[:-1]] == [40] * (tuning.OCTAVE_CHANGE_READINGS - 1)
    assert states[-1].midi_note == 52


def test_the_shown_cents_hold_still_while_the_readings_jitter():
    tracker = tuning.PitchTracker()
    jitter = np.random.default_rng(5).uniform(-0.01, 0.01, 80)
    states = feed(tracker, list(69.03 + jitter))
    shown = {state.shown_cents for state in states[tuning.SMOOTHING_READINGS:] if state is not None}
    assert shown == {3}


def test_a_short_gap_keeps_the_note_and_a_long_one_clears_it():
    tracker = tuning.PitchTracker()
    feed(tracker, [69.0] * 5)
    assert feed(tracker, [None] * (tuning.EMPTY_READINGS_TO_CLEAR - 1))[-1].midi_note == 69
    assert feed(tracker, [None])[-1] is None


def test_with_strings_the_tracker_points_to_the_nearest_one_and_resets_when_they_change():
    tracker = tuning.PitchTracker(targets=(40, 45, 50))
    state = feed(tracker, [44.2] * 4)[-1]
    assert state.midi_note == 45 and state.cents == pytest.approx(-80.0, abs=0.5)
    tracker.configure(440.0, (40, 45, 50, 55))
    assert tracker.state is None


def waveform(kind: str, frequency_hz: float, seconds: float = 1.0, noise_level: float = 0.0, seed: int = 1
             ) -> np.ndarray:
    time = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    if kind == "sine":
        tone = np.sin(2 * np.pi * frequency_hz * time)
    elif kind == "sawtooth":
        tone = 2.0 * ((frequency_hz * time) % 1.0) - 1.0
    else:
        return string_tone(frequency_hz, [0.25 if frequency_hz < 60 else 1.0, 0.8, 0.5, 0.4, 0.3, 0.2, 0.15, 0.1],
                           inharmonicity=4e-4, seconds=seconds, decay_per_second=1.0, noise_level=noise_level,
                           seed=seed)
    tone = 0.3 * tone + noise_level * np.random.default_rng(seed).standard_normal(len(time))
    return tone.astype(np.float32)


@pytest.mark.parametrize("kind", ["sine", "sawtooth", "pluck"])
@pytest.mark.parametrize("noise_level", [0.0, 0.03])
@pytest.mark.parametrize("frequency_hz", [41.2, 82.41, 110.0, 440.0, 1318.5])
def test_steady_tones_read_their_pitch_without_octave_errors(kind, noise_level, frequency_hz):
    """The tuner's reading (single window and needle) on the 3 waveforms at a bass's low E, a guitar's low E, A2, A4
    and E6, clean and with noise: the needle within 1 cent above 80 Hz and 3 at 41 Hz, a single window within 1.5 and
    5, never an octave away."""
    expected = frequency_hz * math.sqrt(1 + 4e-4) if kind == "pluck" else frequency_hz
    settled = int(0.5 / tuning.READING_INTERVAL_SECONDS)
    readings = readings_of(waveform(kind, frequency_hz, 0.85, noise_level))
    states = [state for state in tracked(readings)[settled:] if state is not None]
    readings = readings[settled:]
    assert all(reading is not None for reading in readings)
    assert max(abs(cents_between(reading.frequency_hz, expected)) for reading in readings) < (
        5.0 if frequency_hz < 60 else 1.5)
    assert max(abs(cents_between(state.frequency_hz, expected)) for state in states) < (
        3.0 if frequency_hz < 60 else 1.0)


@pytest.mark.parametrize("frequency_hz", [41.2, 110.0, 1318.5])
def test_the_coarse_period_is_clear_on_a_periodic_tone_and_unclear_on_noise(frequency_hz):
    coarse = tuning.coarse_period_hz(waveform("sawtooth", frequency_hz, 0.3), SAMPLE_RATE)
    assert coarse is not None and coarse[0] == pytest.approx(frequency_hz, rel=0.005) and coarse[1] > 0.9
    noise = np.random.default_rng(2).standard_normal(int(0.3 * SAMPLE_RATE)).astype(np.float32)
    unclear = tuning.coarse_period_hz(noise, SAMPLE_RATE)
    assert unclear is None or unclear[1] < tuning.MIN_CLARITY


@pytest.mark.parametrize(("before_hz", "after_hz", "limit_seconds"),
                         [(440.0, 493.88, 0.07), (1318.5, 1480.0, 0.07), (110.0, 123.47, 0.1), (82.41, 92.5, 0.12)])
def test_a_pitch_change_reaches_the_reading_and_the_needle_fast(before_hz, after_hz, limit_seconds):
    signal = np.concatenate([waveform("pluck", before_hz, 1.0), waveform("pluck", after_hz, 1.0, seed=2)])
    change = 1.0
    tracker = tuning.PitchTracker(440.0)
    detector = tuning.PitchDetector()
    step = int(tuning.READING_INTERVAL_SECONDS * SAMPLE_RATE)
    expected_note = tuning.nearest_note(after_hz)[0]
    for end in range(WINDOW_FRAMES, len(signal) + 1, step):
        reading = detector.detect(signal[end - WINDOW_FRAMES:end], SAMPLE_RATE)
        state = tracker.update(None if reading is None else reading.frequency_hz)
        if end / SAMPLE_RATE >= change and state is not None and state.midi_note == expected_note \
                and abs(cents_between(state.frequency_hz, after_hz)) < 10.0:
            assert end / SAMPLE_RATE - change < limit_seconds
            return
    pytest.fail("the needle never reached the new pitch")


def test_a_bass_low_e_is_read_a_pure_tone_included_not_an_octave_up():
    reading = tuning.PitchDetector().detect(waveform("sine", 41.2, 0.3), SAMPLE_RATE)
    assert reading is not None and abs(cents_between(reading.frequency_hz, 41.2)) < 1.0
    assert tuning.note_name(reading.midi_note) == "E1"


def test_the_sample_ring_returns_the_latest_samples_across_its_wrap():
    ring = tuning.SampleRing()
    assert ring.latest(0.1) is None
    stream = np.arange(int(1.3 * 1000), dtype=np.float32)
    for start in range(0, len(stream), 170):
        ring.append(stream[start:start + 170], 1000)
    window, sample_rate = ring.latest(0.3)
    assert sample_rate == 1000
    assert np.array_equal(window, stream[-300:])
    ring.clear()
    assert ring.latest(0.1) is None
