"""Held notes cut into pieces by an engine: the re-attack detector on synthetic tones and the joining of the notes."""
import numpy as np
import pytest

from zapada.transcription import held_notes
from zapada.transcription.held_notes import (
    MAX_GAP_SECONDS,
    REATTACK_THRESHOLDS,
    SAMPLE_RATE,
    Junction,
    find_junctions,
    join_held_notes,
    join_notes,
    measure_junctions,
    plan_spans,
)
from zapada.transcription.notes_io import pieces_of

PITCH = 69


def note(pitch: int, start: float, end: float, velocity: int | None = 80) -> dict:
    return {"pitch": pitch, "start": start, "end": end, "velocity": velocity, "hand": None}


def harmonic_tone(pitch: int, seconds: float, vibrato_cents: float = 20.0) -> np.ndarray:
    """A bowed-like tone: 5 harmonics, a 5.5 Hz vibrato and a little noise, at -20 dBFS."""
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    frequency = 440.0 * 2 ** ((pitch - 69) / 12) * 2 ** (vibrato_cents / 1200 * np.sin(2 * np.pi * 5.5 * t))
    phase = 2 * np.pi * np.cumsum(frequency) / SAMPLE_RATE
    tone = sum(np.sin(harmonic * phase) / harmonic for harmonic in range(1, 6))
    noise = np.random.default_rng(0).normal(0.0, 0.002, len(t))
    return (0.1 * tone / np.abs(tone).max() + noise).astype(np.float32)


def with_reattack(samples: np.ndarray, seconds: float, dip_db: float = 18.0, dip_seconds: float = 0.04,
                  attack_seconds: float = 0.015) -> np.ndarray:
    """The tone with a new attack at `seconds`: the level falls `dip_db` over `dip_seconds` (the bow stops or the
    tongue cuts the air) and comes back in `attack_seconds`."""
    envelope = np.ones(len(samples))
    stop = int(seconds * SAMPLE_RATE)
    fall = int(dip_seconds * SAMPLE_RATE)
    floor = 10 ** (-dip_db / 20)
    envelope[stop - fall:stop] = np.linspace(1.0, floor, fall)
    rise = int(attack_seconds * SAMPLE_RATE)
    envelope[stop:stop + rise] = np.linspace(floor, 1.0, rise)
    return (samples * envelope).astype(np.float32)


def test_a_held_tone_cut_without_a_gap_comes_back_as_one_note():
    samples = harmonic_tone(PITCH, 3.0)
    notes = [note(PITCH, 0.2, 1.4, 70), note(PITCH, 1.4, 2.8, 90)]
    joined = join_held_notes(notes, samples)
    assert joined == [{"pitch": PITCH, "start": 0.2, "end": 2.8, "velocity": 90, "hand": None, "pieces": 2}]


def test_a_tone_cut_in_three_keeps_the_first_onset_the_last_end_and_counts_its_pieces():
    samples = harmonic_tone(PITCH, 3.0)
    notes = [note(PITCH, 0.2, 1.0, 60), note(PITCH, 1.0, 1.9, 100), note(PITCH, 1.92, 2.8, 50)]
    joined = join_held_notes(notes, samples)
    assert len(joined) == 1 and pieces_of(joined[0]) == 3
    assert (joined[0]["start"], joined[0]["end"], joined[0]["velocity"]) == (0.2, 2.8, 100)


def test_a_repeated_tone_with_a_dip_stays_two_notes():
    samples = with_reattack(harmonic_tone(PITCH, 3.0), 1.4)
    notes = [note(PITCH, 0.2, 1.4), note(PITCH, 1.4, 2.8)]
    assert join_held_notes(notes, samples) == notes
    measures = measure_junctions(find_junctions(notes), samples)
    assert REATTACK_THRESHOLDS.is_reattack(measures[0])


def test_a_soft_bow_change_without_silence_is_still_a_reattack():
    """A dip of 8 dB, much shallower than a rest: the level and the pitch energy fall and rise again."""
    samples = with_reattack(harmonic_tone(PITCH, 3.0), 1.4, dip_db=8.0, dip_seconds=0.03)
    notes = [note(PITCH, 0.2, 1.4), note(PITCH, 1.4, 2.8)]
    assert len(join_held_notes(notes, samples)) == 2


def test_the_engine_onset_may_fall_a_little_after_the_real_attack():
    samples = with_reattack(harmonic_tone(PITCH, 3.0), 1.4)
    notes = [note(PITCH, 0.2, 1.43), note(PITCH, 1.43, 2.8)]
    assert len(join_held_notes(notes, samples)) == 2


def test_only_same_pitch_notes_close_enough_are_junctions():
    notes = [note(60, 0.0, 1.0), note(62, 1.0, 2.0), note(60, 1.0 + MAX_GAP_SECONDS + 0.01, 2.0),
             note(64, 0.0, 1.0), note(64, 0.98, 2.0), note(67, 0.0, 1.0), note(67, 1.05, 2.0)]
    junctions = find_junctions(notes)
    assert [(junction.first, junction.second) for junction in junctions] == [(3, 4), (5, 6)]
    assert junctions[0].seconds == 0.98 and junctions[0].first_start == 0.0 and junctions[0].second_end == 2.0


def test_notes_without_junctions_are_returned_untouched_without_reading_the_audio():
    notes = [note(60, 0.0, 1.0), note(62, 1.0, 2.0)]
    assert join_held_notes(notes, np.zeros(0, np.float32)) is notes


def test_joining_keeps_the_engine_order_and_leaves_the_other_notes_alone():
    notes = [note(60, 0.0, 1.0), note(72, 0.5, 0.7), note(60, 1.0, 2.0, 100), note(60, 2.0, 3.0, None)]
    joined = join_notes(notes, [(0, 2), (2, 3)])
    assert joined == [{**notes[0], "end": 3.0, "velocity": 100, "pieces": 3}, notes[1]]
    assert notes[0]["end"] == 1.0 and "pieces" not in notes[0]


def test_joining_notes_already_joined_adds_their_pieces():
    joined = join_notes([{**note(60, 0.0, 1.0), "pieces": 2}, {**note(60, 1.0, 2.0), "pieces": 3}], [(0, 1)])
    assert pieces_of(joined[0]) == 5


@pytest.mark.parametrize("value, pieces", [(None, 1), (True, 1), (0, 1), ("2", 1), (1, 1), (4, 4)])
def test_pieces_of_a_note_is_one_unless_it_was_joined(value, pieces):
    assert pieces_of({"pieces": value}) == pieces


def test_long_tracks_are_analyzed_in_bounded_spans_around_the_junctions():
    seconds = [*np.arange(5.0, 150.0, 0.5), 180.0]
    junctions = [Junction(0, 1, 60, value, value - 0.5, value + 0.5) for value in seconds]
    spans = plan_spans(junctions, held_notes.frame_of(200.0))
    longest = held_notes.frames_in(held_notes.MAX_SPAN_SECONDS)
    assert len(spans) == 4 and all(last - first <= longest for first, last in spans)
    window = held_notes.frames_in(held_notes.WINDOW_SECONDS)
    for value in seconds:
        frame = held_notes.frame_of(value)
        assert any(first <= frame - window and frame + window < last for first, last in spans)


def test_a_junction_at_the_very_start_or_end_of_the_track_is_measured():
    samples = harmonic_tone(PITCH, 1.0)
    notes = [note(PITCH, 0.0, 0.01), note(PITCH, 0.01, 0.5), note(PITCH, 0.5, 0.99), note(PITCH, 0.99, 1.0)]
    measures = measure_junctions(find_junctions(notes), samples)
    assert len(measures) == 3 and all(np.isfinite(list(vars(value).values())).all() for value in measures)
