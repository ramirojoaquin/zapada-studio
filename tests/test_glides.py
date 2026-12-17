"""Glides of a one-line part: the detector on synthetic pitch curves (glides yes; vibrato, re-attacked steps, a
keyboard's note changes and slurred scales no), their attachment to the notes and their pitch bend."""
import numpy as np
import pytest

from zapada.instruments.catalog import load_catalog
from zapada.instruments.model import GLIDING_INSTRUMENTS
from zapada.transcription.glides import (
    GLIDE_KEY,
    MAX_SECONDS,
    Glide,
    attach_glides,
    bend_points,
    detect_glides,
    find_glides,
    parse_glide,
)

STEP = 0.016


def held(pitch: float, seconds: float, vibrato: float = 0.0, rate: float = 5.5) -> np.ndarray:
    """A held pitch with a vibrato of +-`vibrato` semitones at `rate` Hz."""
    times = np.arange(round(seconds / STEP)) * STEP
    return pitch + vibrato * np.sin(2 * np.pi * rate * times)


def ramp(source: float, target: float, seconds: float) -> np.ndarray:
    """A smooth glide (an S curve) without its 2 ends."""
    count = round(seconds / STEP)
    shape = (1 - np.cos(np.linspace(0, np.pi, count + 2)[1:-1])) / 2
    return source + (target - source) * shape


def curve(*pieces: np.ndarray, start: float = 0.0) -> dict:
    values = np.concatenate(pieces)
    return {"start": start, "step": STEP,
            "midi": [None if np.isnan(value) else round(float(value), 2) for value in values]}


def gap(seconds: float) -> np.ndarray:
    return np.full(round(seconds / STEP), np.nan)


def note(pitch: int, start: float, end: float) -> dict:
    return {"pitch": pitch, "start": start, "end": end, "velocity": 80, "hand": None}


def a_glide(source: int = 60, target: int = 65, start: float = 0.5, seconds: float = 0.3) -> Glide:
    count = round(seconds / STEP) + 1
    cents = tuple(round(value) for value in np.linspace(0, (target - source) * 100, count))
    return Glide(start, round(start + (count - 1) * STEP, 4), source, target, STEP, cents)


def test_a_glide_between_two_held_notes_is_found_with_its_pitches_and_span():
    found = find_glides(curve(held(60, 0.5, 0.2), ramp(60, 65, 0.3), held(65, 0.5, 0.2), start=2.0))
    assert len(found) == 1
    glide = found[0]
    assert (glide.source, glide.target) == (60, 65)
    assert 2.4 < glide.start < 2.55 and 2.75 < glide.end < 2.9
    times, pitches = glide.path()
    assert len(times) == len(glide.cents) and pitches[0] < 60.4 and pitches[-1] > 64.6
    assert np.all(np.diff(pitches) > -0.01)


def test_a_falling_glide_and_a_glide_into_an_out_of_tune_note_are_found():
    assert [(glide.source, glide.target) for glide in find_glides(
        curve(held(66, 0.4, 0.3), ramp(66, 59, 0.32), held(59.2, 0.4, 0.3)))] == [(66, 59)]
    assert [(glide.source, glide.target) for glide in find_glides(
        curve(held(72, 0.4, 0.3), ramp(72, 75.7, 0.2), held(75.7, 0.6, 0.1)))] == [(72, 76)]


def test_a_held_note_with_vibrato_is_not_a_glide():
    assert find_glides(curve(held(64, 3.0, 0.5))) == []
    assert find_glides(curve(held(64.4, 3.0, 0.6, rate=7.0))) == []


def test_a_re_attacked_step_is_not_a_glide():
    # The new attack: the tracker loses the pitch for a moment, or it jumps from one pitch to the other.
    assert find_glides(curve(held(60, 0.5, 0.2), ramp(60, 62, 0.05), gap(0.05), ramp(63, 65, 0.05),
                             held(65, 0.5, 0.2))) == []
    assert find_glides(curve(held(60, 0.5, 0.2), held(65, 0.5, 0.2))) == []


def test_a_keyboard_note_change_is_not_a_glide():
    # A bandoneon changes reeds: the tracker blends the 2 pitches for a frame or two, then the new note holds.
    assert find_glides(curve(held(60, 0.5), np.array([61.4, 62.6]), held(63, 0.5))) == []
    assert find_glides(curve(held(71, 0.5), np.array([73.0, 73.0, 73.2, 73.4, 73.5, 73.5, 73.6]),
                             held(74, 0.5))) == []


def test_a_slurred_scale_is_not_a_glide():
    steps = [np.concatenate([held(pitch, 0.064, 0.05), ramp(pitch, pitch + 1, 0.016)]) for pitch in range(66, 71)]
    assert find_glides(curve(held(66, 0.4, 0.2), *steps, held(71, 0.4, 0.2))) == []


def test_glides_too_slow_too_wide_or_with_a_gap_are_not_kept():
    assert find_glides(curve(held(60, 0.5), ramp(60, 65, MAX_SECONDS + 0.2), held(65, 0.5))) == []
    assert find_glides(curve(held(50, 0.5), ramp(50, 64, 0.3), held(64, 0.5))) == []
    rising = ramp(60, 65, 0.3)
    rising[8] = np.nan
    assert find_glides(curve(held(60, 0.5), rising, held(65, 0.5))) == []


def test_a_track_without_a_curve_has_no_glides():
    assert detect_glides(None) == []
    assert detect_glides({"start": 0.0, "step": STEP, "midi": []}) == []


def test_the_glide_goes_in_the_note_it_leaves_and_the_notes_it_passes_through_go_away():
    glide = a_glide()
    notes = [note(60, 0.0, 0.6), note(62, 0.62, 0.66), note(63, 0.68, 0.72), note(65, 0.7, 1.4)]
    attached = attach_glides(notes, [glide])
    assert [entry["pitch"] for entry in attached] == [60, 65]
    assert attached[0][GLIDE_KEY] == glide.to_dict() and GLIDE_KEY not in attached[1]
    assert parse_glide(attached[0][GLIDE_KEY]) == glide


def test_the_note_a_glide_leaves_lasts_until_the_one_it_reaches_and_a_stray_note_inside_it_goes_away():
    # The engine ended the note just before the glide and read a stray note an octave off while it slid.
    notes = [note(60, 0.0, 0.48), note(72, 0.48, 0.56), note(65, 0.62, 1.4)]
    attached = attach_glides(notes, [a_glide()])
    assert [(entry["pitch"], entry["start"], entry["end"]) for entry in attached] == [(60, 0.0, 0.62),
                                                                                      (65, 0.62, 1.4)]
    assert GLIDE_KEY in attached[0]


def test_a_glide_inside_a_single_note_stays_in_that_note():
    attached = attach_glides([note(60, 0.0, 1.4)], [a_glide()])
    assert len(attached) == 1 and attached[0][GLIDE_KEY]["to"] == 65


def test_a_glide_with_no_note_at_its_pitches_is_left_out():
    assert GLIDE_KEY not in attach_glides([note(58, 0.0, 0.6), note(65, 0.7, 1.4)], [a_glide()])[0]
    assert all(GLIDE_KEY not in entry for entry in attach_glides([note(60, 0.0, 0.6), note(67, 0.7, 1.4)],
                                                                 [a_glide()]))


def test_an_invalid_glide_is_ignored():
    assert parse_glide(None) is None
    assert parse_glide({"start": 1.0, "end": 0.5, "from": 60, "to": 62, "step": STEP, "cents": [0, 200]}) is None
    assert parse_glide({"start": 1.0, "end": 1.5, "from": 60, "to": 62, "step": STEP, "cents": "x"}) is None


def test_the_bend_follows_the_glide_over_the_note_sounding_and_comes_back_to_zero():
    glide = a_glide()
    attached = attach_glides([note(60, 0.0, 0.7), note(65, 0.7, 1.4)], [glide])
    points = bend_points(attached)
    times = np.array([time for time, _ in points])
    bends = np.array([bend for _, bend in points])
    assert np.all(np.diff(times) >= 0)
    before = times < 0.7
    assert bends[before][0] == pytest.approx(0.0) and bends[before].max() == pytest.approx(
        (glide.cents[np.flatnonzero(before)[-1]]) / 100, abs=0.01)
    assert np.all(bends[~before] <= 0.01) and points[-1] == (glide.end, 0.0)


def test_a_glide_inside_one_note_holds_its_bend_until_the_note_ends():
    points = bend_points(attach_glides([note(60, 0.0, 1.4)], [a_glide()]))
    assert points[-2] == (a_glide().end, 5.0) and points[-1] == (1.4, 0.0)


def test_notes_without_glides_bend_nothing():
    assert bend_points([note(60, 0.0, 1.0), note(62, 1.0, 2.0)]) == []


def test_the_sheets_that_can_glide_are_one_line_and_never_keyboards_or_frets():
    catalog = load_catalog()
    assert all(catalog.get(instrument_id) for instrument_id in GLIDING_INSTRUMENTS)
    gliding = {instrument.id for instrument in catalog.instruments if instrument.can_glide}
    assert {"violin", "viola", "cello", "double-bass", "trombone-tenor", "bass-trombone", "clarinet-bb", "tenor",
            "fretless-bass"} <= gliding
    assert not gliding & {"bandoneon", "piano-accordion", "button-accordion", "stradella-accordion", "piano",
                          "organ", "guitar", "bass-4-string", "trumpet-bb", "flute"}
