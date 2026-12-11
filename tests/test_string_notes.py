"""Notes in the string viewers (F9a): string, fret and finger with the chosen tuning, capo and zone;
position and finger on bowed strings; what sounds, the current chord and the next one; the suggested strumming."""
import numpy as np

from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note
from zapada.instruments.string_notes import (
    DOWN,
    REST,
    UP,
    build_bowed_notes,
    build_fretted_notes,
    build_strums,
    chord_at,
    interval_label,
    next_chord,
)
from zapada.instruments.tablature import instrument_neck

CATALOG = load_catalog()
GUITAR = CATALOG.get("guitar")
# A minor and C major open (1 s each) and then 2 loose notes.
A_MINOR = [45, 52, 57, 60, 64]
C_MAJOR = [48, 52, 55, 60, 64]


def chords_and_melody():
    pitches = np.array(A_MINOR + C_MAJOR + [67, 69])
    starts = np.array([0.0] * 5 + [1.0] * 5 + [2.0, 2.5])
    return starts, starts + 0.9, pitches


def test_the_guitar_puts_each_note_with_its_finger():
    notes = build_fretted_notes(*chords_and_melody(), GUITAR, 0, instrument_neck(GUITAR))
    first = notes.event_notes(0)
    assert [(int(notes.strings[i]), int(notes.frets[i]), int(notes.fingers[i])) for i in first] == [
        (1, 0, 0), (2, 2, 2), (3, 2, 3), (4, 1, 1), (5, 0, 0)]
    assert notes.event_count == 4 and notes.dropped == 0
    # Each note sounds what the part asks for.
    assert (np.asarray(GUITAR.strings)[notes.strings] + notes.frets == notes.pitches).all()


def test_what_sounds_the_chord_and_the_next_one():
    notes = build_fretted_notes(*chords_and_melody(), GUITAR, 0, instrument_neck(GUITAR))
    assert list(notes.sounding(0.5)) == [0, 1, 2, 3, 4]
    assert notes.current_event(1.5) == 1 and list(notes.upcoming_events(1.5, 3)) == [2, 3]
    current = chord_at(notes, 0.5)
    assert current.symbol == "Am"
    assert next_chord(notes, 0.5, current)[1].symbol == "C"
    # In the melody (one note) the last chord still holds.
    assert chord_at(notes, 2.6).symbol == "C"
    assert interval_label(60, current) == "3" and interval_label(57, current) == "R"


def test_the_transposition_and_the_capo_move_the_fretboard():
    starts, ends, pitches = chords_and_melody()
    shifted = build_fretted_notes(starts, ends, pitches, GUITAR, 2, instrument_neck(GUITAR))
    assert (shifted.pitches == pitches + 2).all()
    capo = build_fretted_notes(starts, ends, pitches + 2, GUITAR, 0, instrument_neck(GUITAR, capo=2))
    # With a capo on 2 the transposed A minor comes out with the same shape, 2 frets higher.
    assert [int(capo.frets[i]) for i in capo.event_notes(0)] == [2, 4, 4, 3, 2]
    assert [int(capo.fingers[i]) for i in capo.event_notes(0)] == [0, 2, 3, 1, 0]


def test_drop_d_lowers_the_sixth():
    drop_d = next(tuning for tuning in GUITAR.tunings if tuning.name == "Drop D")
    notes = build_fretted_notes(np.array([0.0]), np.array([1.0]), np.array([parse_note("D2")]), GUITAR, 0,
                                instrument_neck(GUITAR, tuning=drop_d.strings))
    assert (int(notes.strings[0]), int(notes.frets[0]), int(notes.fingers[0])) == (0, 0, 0)


def test_the_fretless_bass_reaches_its_range():
    fretless = CATALOG.get("fretless-bass")
    notes = build_fretted_notes(np.array([0.0]), np.array([1.0]), np.array([parse_note("C3")]), fretless, 0,
                                instrument_neck(fretless))
    assert len(notes) == 1 and int(notes.frets[0]) > 0


def test_the_violin_reads_the_melody_with_position_and_finger_and_shifts_the_octave():
    violin = CATALOG.get("violin")
    # A4 open, B4 and C#5 on the A string; the G2 does not fit on the violin and goes up an octave.
    pitches = np.array([parse_note(name) for name in ("A4", "B4", "C#5", "G2")])
    starts = np.arange(4.0)
    notes = build_bowed_notes(starts, starts + 0.9, pitches, violin, 0)
    assert notes.strings.tolist()[:3] == [2, 2, 2]
    assert notes.fingers.tolist()[:3] == [0, 1, 2] and notes.hand_positions.tolist()[:3] == [0, 1, 1]
    assert int(notes.pitches[3]) == parse_note("G3") and notes.octave_shift() == 1
    fixed = build_bowed_notes(starts[:3], starts[:3] + 0.9, pitches[:3], violin, 0, fixed_position=3)
    assert set(fixed.hand_positions.tolist()) <= {0, 3}


def test_a_chord_on_the_violin_plays_the_highest_note_and_a_double_stop_on_the_neighboring_string():
    violin = CATALOG.get("violin")
    # A4 open on the A string; F#4 falls on the D one with the hand in 1st position; D4 does not fit.
    notes = build_bowed_notes(np.array([0.0, 0.02, 0.01]), np.ones(3), np.array([62, 66, 69]), violin, 0)
    assert notes.pitches.tolist() == [69, 66] and notes.dropped == 1
    assert notes.strings.tolist() == [2, 1] and notes.fingers.tolist() == [0, 2]
    assert notes.starts.tolist() == [0.0, 0.0] and notes.event_count == 1
    assert notes.event_notes(0)[0] == 0


def test_the_double_stop_goes_with_the_hand_of_the_top_note_and_does_not_last_longer_than_it():
    violin = CATALOG.get("violin")
    # E5 open and B4 with finger 1 on the A string (1st position): double stop, cut where the E5 ends.
    notes = build_bowed_notes(np.zeros(2), np.array([0.8, 2.0]), np.array([76, 71]), violin, 0)
    assert notes.pitches.tolist() == [76, 71] and notes.ends.tolist() == [0.8, 0.8]
    # C#5 with finger 2 on the A string: A#4 on the D string asks for the 2nd position and is not played.
    notes = build_bowed_notes(np.zeros(2), np.ones(2), np.array([73, 70]), violin, 0)
    assert notes.pitches.tolist() == [73] and notes.dropped == 1


def test_a_voice_entering_below_a_higher_note_that_keeps_sounding_is_not_played():
    violin = CATALOG.get("violin")
    # The E5 sounds from 0 to 2 s; the A4 enters at 0.5 s under it and is not played; the G5 enters at 1 s and cuts the
    # E5.
    notes = build_bowed_notes(np.array([0.0, 0.5, 1.0]), np.array([2.0, 1.5, 3.0]), np.array([76, 69, 79]),
                              violin, 0)
    assert notes.pitches.tolist() == [76, 79] and notes.dropped == 1
    assert notes.ends.tolist() == [1.0, 3.0]


def test_each_violin_attack_starts_on_its_first_note_and_does_not_merge_with_the_next():
    violin = CATALOG.get("violin")
    # D4 and A4 are one attack (the A4 enters 25 ms later); D5 enters 40 ms after D4, 15 ms from the A4.
    notes = build_bowed_notes(np.array([0.0, 0.025, 0.04]), np.array([1.0, 1.0, 1.0]), np.array([62, 69, 74]),
                              violin, 0)
    assert notes.pitches.tolist() == [69, 62, 74]
    assert notes.starts.tolist() == [0.0, 0.0, 0.04]
    assert notes.event_first.tolist() == [0, 2, 3]


def test_the_strum_goes_down_on_even_eighths_and_up_on_odd_ones():
    ukulele = CATALOG.get("ukulele")
    chord = [60, 64, 67, 69]
    # Down, down-up, up-down-up at 0.25 s per eighth: the folk pattern.
    slots = [0, 2, 3, 5, 6, 7]
    starts = np.repeat([slot * 0.25 for slot in slots], 4)
    notes = build_fretted_notes(starts, starts + 0.2, np.tile(chord, len(slots)), ukulele, 0,
                                instrument_neck(ukulele))
    strums = build_strums(notes, "suggested")
    assert strums.is_down.tolist() == [True, True, False, False, True, False]
    assert strums.pattern == (DOWN, REST, DOWN, UP, REST, UP, DOWN, UP)
    assert build_strums(notes, "down").is_down.all()
    assert build_strums(notes, "alternate").is_down.tolist() == [True, False] * 3


def test_a_melody_has_no_strum():
    ukulele = CATALOG.get("ukulele")
    notes = build_fretted_notes(np.arange(4.0), np.arange(4.0) + 0.5, np.array([60, 62, 64, 65]), ukulele, 0,
                                instrument_neck(ukulele))
    assert len(build_strums(notes, "suggested")) == 0
