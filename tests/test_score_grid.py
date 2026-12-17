"""Tests of quantization and the grid (pure logic)."""
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools.grid import beat_position, choose_beat_divisions, estimate_fixed_beats, notatable_length, quantize_notes

STEADY_BEATS = [i * 0.5 for i in range(20)]


def make_note(start, end, pitch=60):
    return {"pitch": pitch, "start": start, "end": end, "velocity": 70, "hand": None}


def test_beat_position_interpolates_and_extrapolates():
    beats = [0.0, 1.0, 3.0]
    assert beat_position(0.5, beats) == 0.5
    assert beat_position(2.0, beats) == 1.5
    assert beat_position(-1.0, beats) == -1.0
    assert beat_position(4.0, beats) == 2.5


def test_quantize_snaps_rubato_onsets_to_sixteenths():
    notes = [make_note(0.02, 0.24), make_note(0.27, 0.49), make_note(0.76, 1.0)]
    quantized = quantize_notes(notes, STEADY_BEATS)
    assert [note.start for note in quantized] == [Fraction(0), Fraction(1, 2), Fraction(3, 2)]


def test_quantize_follows_a_tempo_map_not_a_fixed_tempo():
    slowing = [0.0, 0.5, 1.1, 1.8, 2.6]  # increasingly slower beats
    notes = [make_note(beat, beat + 0.3) for beat in slowing[:4]]
    assert [note.start for note in quantize_notes(notes, slowing)] == [0, 1, 2, 3]


def test_triplet_beat_is_detected():
    fractions = [0.0, 1 / 3, 2 / 3]
    assert choose_beat_divisions([0.01, 0.34, 0.66]) == 3
    assert choose_beat_divisions([0.0, 0.25, 0.5, 0.75]) == 4
    assert choose_beat_divisions(fractions[:1]) == 4


def test_triplet_onsets_quantize_to_thirds():
    notes = [make_note(0.0, 0.16), make_note(0.168, 0.33), make_note(0.33, 0.5)]
    quantized = quantize_notes(notes, STEADY_BEATS)
    assert [note.start for note in quantized] == [Fraction(0), Fraction(1, 3), Fraction(2, 3)]


def test_short_notes_get_a_minimum_duration():
    quantized = quantize_notes([make_note(0.0, 0.01)], STEADY_BEATS)
    assert quantized[0].end - quantized[0].start == Fraction(1, 4)


def test_fixed_beat_estimate_finds_the_tempo():
    notes = [make_note(0.2 + i * 0.6, 0.2 + i * 0.6 + 0.4) for i in range(40)]  # 100 ppm
    beats, downbeats = estimate_fixed_beats(notes)
    assert abs((beats[1] - beats[0]) - 0.6) < 0.02
    assert downbeats[1] - downbeats[0] == beats[4] - beats[0]


def test_notatable_length_keeps_start_and_end_on_one_grid():
    from omr_tools.grid import notatable_length
    assert notatable_length(Fraction(2, 3), Fraction(11, 12)) == Fraction(1, 3)
    assert notatable_length(Fraction(0), Fraction(1)) == Fraction(1)
    assert notatable_length(Fraction(1, 4), Fraction(3, 4)) == Fraction(1, 2)
    assert notatable_length(Fraction(0), Fraction(2, 3)) == Fraction(2, 3)


def test_is_writable_cuts_at_beats_and_needs_one_grid_per_piece():
    from omr_tools.grid import is_writable
    assert is_writable(Fraction(3, 4), Fraction(4, 3))  # a sixteenth and then a third of the next beat
    assert not is_writable(Fraction(5, 4), Fraction(5, 3))  # mixes quarters and thirds on the same beat
    assert is_writable(Fraction(0), Fraction(2))
    assert not is_writable(Fraction(1), Fraction(1))


def test_a_triplet_note_never_runs_over_the_next_onset():
    start, next_start = Fraction(2, 3), Fraction(5, 4)
    assert start + notatable_length(start, Fraction(4, 3), next_start) == next_start


def test_a_glide_keeps_through_the_quantization_as_its_interval():
    glide = {"start": 0.9, "end": 1.1, "from": 64, "to": 59, "step": 0.1, "cents": [0, -250, -500]}
    notes = [{"pitch": 64, "start": 0.0, "end": 1.0, "glide": glide}, {"pitch": 59, "start": 1.0, "end": 2.0},
             {"pitch": 60, "start": 2.0, "end": 2.5, "glide": "not a glide"}]
    assert [quantized.glide for quantized in quantize_notes(notes, STEADY_BEATS)] == [-5, 0, 0]
