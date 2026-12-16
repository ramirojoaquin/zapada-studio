"""The pure logic of the exported score: the bar grid with one meter, the rhythm spelling, the key a transposing
instrument reads, the plan of each part (order, range, abbreviations, brackets, sounds) and the percussion staves."""
from __future__ import annotations

import re
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

import pytest

from zapada.instruments.catalog import load_catalog
from zapada.score.harmony import find_key
from zapada.score.meter import (
    PLAYBACK_DRIFT_SECONDS,
    build_bar_grid,
    fix_tempo_octaves,
    merge_short_bars,
    playback_tempos,
    tempo_marks,
)
from zapada.score.percussion_notation import (
    KIT_STAFF,
    load_kit_positions,
    load_lane_notations,
    percussion_staves,
    stroke_for,
)
from zapada.score.rhythm_spelling import spell_note, spell_rest
from zapada.score.score_parts import build_score_part
from zapada.score.score_plan import (
    GROUP_BRACKET,
    MUSICXML_SOUNDS,
    best_octave_shift,
    part_groups,
    plan_score,
    unique_abbreviations,
)
from zapada.score.work_key import written_key

SOUNDS_FILE = Path(__file__).parent / "data" / "musicxml" / "sounds.xml"
F = Fraction


def steady_beats(count: int, period: float = 0.6, start: float = 0.0) -> list[float]:
    return [start + index * period for index in range(count)]


def test_a_steady_song_in_four_gets_whole_bars_of_four_and_one_tempo():
    beats = steady_beats(33)
    grid = build_bar_grid(beats, beats[::4])
    assert grid.meter == 4 and {length for _, length in grid.bars} == {4}
    assert tempo_marks(grid) == [(0, 100)]


def test_a_downbeat_one_beat_early_makes_no_meter_jump():
    """The tracker's downbeats drift by a beat in the middle: the score keeps 4/4 instead of a 3/4 or 1/4 bar."""
    beats = steady_beats(41)
    downbeats = [*beats[0:16:4], beats[17], beats[21], *beats[24:41:4]]
    grid = build_bar_grid(beats, downbeats)
    assert grid.meter == 4
    assert all(length >= 4 for _, length in grid.bars[1:])


def test_a_beat_squeezed_into_a_break_is_dropped_and_a_real_five_beat_bar_stays():
    """From bar 7 the tracker's downbeats come one beat later. With 2 short beats before them (one beat too many in a
    break) the extra beat goes and every bar is 4/4; with even beats the 5-beat bar is real and stays."""
    even = steady_beats(61)
    downbeats = [*even[0:28:4], *even[29:61:4]]
    assert sorted({length for _, length in build_bar_grid(even, downbeats).bars}) == [4, 5]
    squeezed = [*even[:27], even[26] + 0.3, *[time - 0.3 for time in even[28:]]]
    grid = build_bar_grid(squeezed, [*squeezed[0:28:4], *squeezed[29:61:4]])
    assert {length for _, length in grid.bars} == {4}


def test_the_playback_tempo_follows_a_band_that_speeds_up():
    """The beats speed up by 4 % over the song: the written tempo stays one mark, while the playback tempo changes so
    every bar line plays within `PLAYBACK_DRIFT_SECONDS` of the recording's."""
    beats = [0.0]
    for index in range(160):
        beats.append(beats[-1] + 0.6 * (1 - 0.04 * index / 160))
    grid = build_bar_grid(beats, beats[::4])
    assert len(tempo_marks(grid)) == 1
    tempos = playback_tempos(grid)
    assert 1 < len(tempos) < len(grid.bars)
    played, current = grid.beats[0], 0.0
    for index, (start, length) in enumerate(grid.bars):
        current = tempos.get(index, current)
        played += 60.0 * length / current
        assert abs(played - grid.beats[start + length]) <= PLAYBACK_DRIFT_SECONDS + 0.01


def test_a_note_a_hair_before_the_first_beat_makes_no_pickup():
    beats = steady_beats(41, start=1.0)
    assert build_bar_grid(beats, beats[::4], start_time=0.97).pickup_beats == 0
    assert build_bar_grid(beats, beats[::4], start_time=0.4).pickup_beats == 1


def test_a_song_in_three_is_written_in_three():
    beats = steady_beats(31)
    assert build_bar_grid(beats, beats[::3]).meter == 3


def test_a_pickup_beat_before_the_first_downbeat_is_a_short_first_bar():
    beats = steady_beats(34)
    grid = build_bar_grid(beats, beats[1::4])
    assert grid.bars[0] == (0, 1) and grid.pickup_beats == 1


def test_beats_tracked_at_double_speed_for_a_while_are_halved():
    doubled = [5.4 + index * 0.3 for index in range(1, 13)]
    beats = [*steady_beats(10), *doubled, *(9.0 + index * 0.6 for index in range(1, 10))]
    gaps = [round(later - earlier, 2) for earlier, later in pairwise(fix_tempo_octaves(beats))]
    assert set(gaps) == {0.6}


def test_a_bar_of_one_beat_joins_the_bar_before_it():
    assert merge_short_bars([(0, 4), (4, 4), (8, 1), (9, 4)], 4) == [(0, 4), (4, 5), (9, 4)]
    assert merge_short_bars([(0, 4), (4, 2), (6, 4)], 4) == [(0, 6), (6, 4)]
    assert merge_short_bars([(0, 1), (1, 1), (2, 4)], 4) == [(0, 1), (1, 1), (2, 4)]  # a pickup stays as it is
    assert merge_short_bars([(0, 4), (4, 4), (8, 1)], 4) == [(0, 4), (4, 4), (8, 1)]  # the last bar is closed later


def test_a_short_bar_after_the_last_note_is_dropped():
    beats = steady_beats(35)
    grid = build_bar_grid(beats, beats[::4], end_time=beats[32])
    assert grid.bars[-1] == (28, 4) and len(grid.beats) == 33


@pytest.mark.parametrize("start, end, pieces", [
    (F(0), F(3), [(F(0), F(3))]),  # a dotted half from beat 1
    (F(1), F(3), [(F(1), F(2)), (F(2), F(3))]),  # from beat 2 it does not cross the middle
    (F(1, 2), F(2), [(F(1, 2), F(1)), (F(1), F(2))]),  # off the beat: cut at the next beat
])
def test_notes_are_cut_where_the_meter_asks(start, end, pieces):
    assert spell_note(start, end, 4) == pieces


def test_rests_are_whole_bar_half_or_per_beat():
    assert spell_rest(F(0), F(4), 4, F(4)) == [(F(0), F(4))]
    assert spell_rest(F(0), F(2), 4, F(4)) == [(F(0), F(2))]
    assert spell_rest(F(1), F(4), 4, F(4)) == [(F(1), F(2)), (F(2), F(4))]
    assert spell_rest(F(1, 2), F(2), 4, F(4)) == [(F(1, 2), F(1)), (F(1), F(2))]


@pytest.mark.parametrize("key_name, transposition, expected", [
    ("C# minor", -2, "Eb minor"),  # never D# minor with 6 sharps when Eb minor reads the same with 6 flats
    ("E major", -2, "F# major"),
    ("C major", -2, "D major"),
    ("C major", -9, "A major"),  # alto sax
    ("Bb major", 0, "Bb major"),
])
def test_a_transposing_instrument_reads_the_closest_key_signature(key_name, transposition, expected):
    written = written_key(find_key(key_name), transposition)
    assert abs(written.sharps) <= 6
    assert written.mode == find_key(expected).mode and written.sharps == find_key(expected).sharps


def test_the_octave_shift_puts_most_notes_in_range():
    assert best_octave_shift([84, 86, 88, 91], 55, 82) == -12  # a high melody for a trumpet
    assert best_octave_shift([60, 62, 64], 55, 82) == 0
    assert best_octave_shift([], 55, 82) == 0


def test_abbreviations_are_unique():
    abbreviations = unique_abbreviations(["Trumpet", "Trombone", "Piano", "Lead vocals", "Backing vocals"])
    assert len(set(abbreviations)) == 5
    assert abbreviations[2] == "Piano" and all(len(text) <= 12 for text in abbreviations)


def score_part(identifier: str, track: str):
    instrument = load_catalog().get(identifier)
    return build_score_part(track, f"track-{track}", instrument.name, instrument)


def test_the_parts_follow_the_orchestral_order():
    parts = [score_part(identifier, track) for identifier, track in (
        ("bass-4-string", "bass"), ("tenor", "lead_vocals"), ("guitar", "guitar"), ("piano", "piano"),
        ("drum-kit", "drums"), ("trombone-tenor", "trombone"), ("trumpet-bb", "trumpet"), ("flute", "flute"))]
    planned = plan_score(parts, {})
    assert [entry.track for entry in planned] == ["flute", "trumpet", "trombone", "drums", "piano", "guitar",
                                                  "lead_vocals", "bass"]


def test_a_part_for_another_instrument_takes_its_clef_range_sound_and_name():
    piano = score_part("piano", "piano")
    planned, = plan_score([piano], {"piano": [36, 48, 60, 72, 96]}, {"piano": "Guitarra"}, {"piano": "guitar"},
                          ("piano",))
    guitar = load_catalog().get("guitar")
    assert planned.part.instrument == "guitar" and planned.part.name == "Guitarra" and not planned.is_grand_staff
    assert planned.has_tablature and planned.tuning == guitar.strings
    assert planned.sound.startswith("pluck.guitar")
    assert all(guitar.range_low <= planned.fit_pitch(pitch) <= guitar.range_high for pitch in (36, 48, 60, 72, 96))


def test_a_trumpet_keeps_its_transposition_and_lyrics_stay_only_on_voices():
    trumpet = plan_score([score_part("trumpet-bb", "trumpet")], {})[0]
    assert trumpet.part.transposition == -2 and trumpet.gm_program == 56
    instrument = load_catalog().get("tenor")
    voice = build_score_part("lead_vocals", "track-lead_vocals", "Voice", instrument, has_lyrics=True)
    flute = plan_score([voice], {}, targets={"lead_vocals": "flute"})[0]
    assert flute.part.instrument == "flute" and not flute.part.has_lyrics


def test_families_of_two_or_more_parts_get_a_bracket():
    groups = part_groups(["woodwind", "brass", "brass", "percussion", "percussion", "keyboard", "voice", "voice"])
    assert [(group.first, group.last, group.symbol) for group in groups] == [
        (1, 2, GROUP_BRACKET), (3, 4, GROUP_BRACKET), (6, 7, GROUP_BRACKET)]


def test_every_sound_is_a_musicxml_4_standard_sound():
    standard = set(re.findall(r'id="([^"]+)"', SOUNDS_FILE.read_text(encoding="utf-8")))
    assert set(MUSICXML_SOUNDS.values()) <= standard
    assert {lane.sound for lane in load_lane_notations().values()} <= standard


def test_drum_kit_strokes_sit_on_the_standard_positions():
    kick, snare, hihat = (stroke_for(note, is_drum_kit=True) for note in (36, 38, 42))
    assert (kick.display_step, kick.display_octave, kick.notehead) == ("F", 4, "normal")
    assert (snare.display_step, snare.display_octave) == ("C", 5)
    assert (hihat.display_step, hihat.display_octave, hihat.notehead) == ("G", 5, "x")
    assert kick.staff == snare.staff == KIT_STAFF and kick.playback_note == 36
    assert all(position.position in range(-2, 12) for position in load_kit_positions().values())


def test_latin_lanes_get_a_one_line_staff_each_with_their_general_midi_sound():
    """A drum kit part writes the kit on the drum set staff; a percussion set gives every lane (the snare and the kick
    too, as the track list shows them) its own 1-line staff."""
    assert [staff.id for staff in percussion_staves([36, 38, 108])] == ["shakers", "snare", "kick"]
    staves = percussion_staves([36, 38, 108, 108, 110, 63, 64], is_drum_kit=True)
    assert staves[0].id == KIT_STAFF and staves[0].lines == 5
    lanes = {staff.id: staff for staff in staves[1:]}
    assert all(staff.lines == 1 for staff in lanes.values())
    shakers = lanes["shakers"].strokes[0]
    assert (shakers.display_step, shakers.display_octave, shakers.notehead, shakers.playback_note) == ("E", 4, "x", 70)
    assert lanes["cowbell-agogo"].strokes[0].playback_note == 56
    congas = sorted((stroke.note, stroke.display_step) for stroke in lanes["congas"].strokes)
    assert congas == [(63, "F"), (64, "D")]  # the high drum above the line, the low one below
