"""Readable notes for an exported score: quiet, very short and doubled notes go, near onsets start together, the grid
follows the tempo and the part, and a held note under moving ones gets its own voice."""
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools.grid import QuantizedNote
from omr_tools.note_cleanup import EIGHTH_DIVISIONS, cleaned_notes, grid_divisions
from omr_tools.voices import split_voices

BEATS = [index * 0.6 for index in range(17)]  # 100 beats per minute: a sixteenth lasts 0.15 s


def note(start: float, end: float, pitch: int = 60, velocity: int = 90, **extra) -> dict:
    return {"start": start, "end": end, "pitch": pitch, "velocity": velocity, **extra}


def test_quiet_and_short_soft_notes_go_and_a_short_loud_one_stays():
    notes = [note(0.0, 0.5, velocity=100), note(0.6, 1.0, velocity=30), note(1.2, 1.22, velocity=60),
             note(1.8, 1.82, velocity=100), note(2.4, 2.9, velocity=80), note(3.0, 3.01, velocity=20, lyric="la")]
    kept = cleaned_notes(notes, BEATS)
    assert [each["start"] for each in kept] == [0.0, 1.8, 2.4, 3.0]


def test_onsets_a_hair_apart_start_together_at_the_loudest_one_and_doubles_merge():
    notes = [note(1.0, 1.5, 60, 70), note(1.02, 1.5, 64, 100), note(1.03, 1.4, 67, 80), note(1.0, 1.2, 64, 90)]
    kept = cleaned_notes(notes, BEATS)
    assert {each["start"] for each in kept} == {1.02}
    assert sorted(each["pitch"] for each in kept) == [60, 64, 67]


def test_the_grid_is_eighths_for_a_part_off_the_sixteenths_or_a_fast_tempo():
    eighths = [note(index * 0.3, index * 0.3 + 0.2) for index in range(16)]
    sixteenths = [note(index * 0.15, index * 0.15 + 0.1) for index in range(32)]
    assert grid_divisions(eighths, BEATS) == EIGHTH_DIVISIONS
    assert grid_divisions(sixteenths, BEATS) == 4
    fast = [index * 0.3 for index in range(17)]  # 200 beats per minute
    assert grid_divisions([note(index * 0.075, index * 0.075 + 0.05) for index in range(32)], fast) == 2


def quantized(pitch: int, start: Fraction, end: Fraction) -> QuantizedNote:
    return QuantizedNote(pitch, start, end, 80, None)


def test_a_note_held_under_moving_ones_is_its_own_voice():
    bass = quantized(48, Fraction(0), Fraction(4))
    melody = [quantized(72 + step, Fraction(step), Fraction(step + 1)) for step in range(4)]
    held, moving = split_voices([bass, *melody])
    assert held == [bass] and moving == melody
    strum = [quantized(pitch, Fraction(0), Fraction(1)) for pitch in (60, 64, 67)]
    assert split_voices(strum) == ([], strum)
