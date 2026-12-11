"""Fretted strings (VIS-11): known passages and properties of the lowest-cost path."""
import pytest

from zapada.instruments.catalog import load_catalog
from zapada.instruments.fretted import (
    StringPosition,
    assign_frets,
    candidate_positions,
    event_fingers,
    finger_for,
    hand_positions,
)
from zapada.instruments.notes import parse_note

STANDARD = load_catalog().get("guitar").strings  # E2 A2 D3 G3 B3 E4


def _fingered_positions(groups, tuning=STANDARD, max_fret=19, capo=0):
    return [[(note.position.string, note.position.fret) for note in event]
            for event in assign_frets(groups, tuning, max_fret, capo)]


def test_open_c_chord_comes_out_in_the_book_shape():
    # C3 E3 G3 C4 E4 = x32010: A, D, G, B, E (strings 1 to 5 counting from E2 = 0)
    voicing = _fingered_positions([[parse_note(n) for n in ("C3", "E3", "G3", "C4", "E4")]])[0]
    assert sorted(voicing) == sorted([(1, 3), (2, 2), (3, 0), (4, 1), (5, 0)])


def test_the_loose_strings_come_out_open_even_if_another_string_has_a_fret():
    # Each string of the tuning sounds alone: open instead of fretted on the string below (D3 = A at the 5th).
    placed = [event[0] for event in _fingered_positions([[midi] for midi in STANDARD])]
    assert placed == [(string, 0) for string in range(6)]


def test_the_open_e_minor_chord_uses_the_6_open_strings_except_the_fretted_ones():
    # E2 B2 E3 G3 B3 E4 = 022000: only A and D are fretted (fret 2); E, G, B and high E, open.
    voicing = _fingered_positions([[parse_note(n) for n in ("E2", "B2", "E3", "G3", "B3", "E4")]])[0]
    assert sorted(voicing) == sorted([(0, 0), (1, 2), (2, 2), (3, 0), (4, 0), (5, 0)])


def test_in_a_passage_the_open_string_note_wins_over_the_fretted_one_on_the_high_fret():
    # G3 among notes of the 1st position: open (string 3), not on fret 5 of D nor on fret 10 of A.
    passage = [parse_note(n) for n in ("E3", "G3", "A3", "G3")]
    placed = [event[0] for event in _fingered_positions([[midi] for midi in passage])]
    assert placed[1] == (3, 0) and placed[3] == (3, 0)


def test_c_major_scale_stays_in_first_position():
    scale = [parse_note(n) for n in ("C4", "D4", "E4", "F4", "G4", "A4", "B4", "C5")]
    frets = [position for event in _fingered_positions([[midi] for midi in scale]) for _, position in event]
    assert max(frets) <= 8
    assert min(frets) >= 0


def test_passage_in_position_v_stays_on_frets_5_to_9_of_the_high_e_string():
    passage = [parse_note(n) for n in ("A4", "B4", "C#5")]
    placed = [event[0] for event in _fingered_positions([[midi] for midi in passage])]
    assert all(string == 5 for string, _ in placed)
    assert all(5 <= fret <= 9 for _, fret in placed)


def test_the_suggestion_does_not_repeat_a_string_within_a_chord():
    chord = [parse_note(n) for n in ("E3", "G3", "B3")]
    result = assign_frets([chord], STANDARD, 19)[0]
    strings = [note.position.string for note in result]
    assert len(set(strings)) == len(strings)


def test_each_note_brings_alternatives_different_from_the_suggested_one():
    result = assign_frets([[parse_note("G3")], [parse_note("B3")]], STANDARD, 19)
    for event in result:
        note = event[0]
        assert note.position not in note.alternatives
        assert len(note.alternatives) >= 1


def test_capo_acts_as_the_open_string():
    # With a capo on fret 2, the capo note on the low E string is fret 2 open.
    positions = candidate_positions(parse_note("F#2"), STANDARD, 19, capo=2)
    assert any(position.open and position.fret == 2 for position in positions)


def test_note_off_the_fretboard_raises_an_error():
    with pytest.raises(ValueError, match="fuera del mástil"):
        assign_frets([[parse_note("C1")]], STANDARD, 19)


def test_without_events_there_is_no_assignment():
    assert assign_frets([], STANDARD, 19) == ()


def test_the_chosen_zone_takes_the_fingering_to_that_part_of_the_fretboard():
    """Position of the guitar viewer: the same melody in the 5th position instead of the 1st."""
    melody = [[parse_note(name)] for name in ("A3", "B3", "C4", "D4")]
    low = _fingered_positions(melody)
    high = [[(note.position.string, note.position.fret) for note in event]
            for event in assign_frets(melody, STANDARD, 19, zone=(5, 8))]
    assert max(fret for event in low for _, fret in event) <= 3
    # Open strings count in any zone; what is fretted stays between frets 5 and 8.
    assert all(5 <= fret <= 8 for event in high for _, fret in event if fret)
    assert sum(1 for event in high for _, fret in event if fret) >= 3


def test_one_finger_per_fret_from_the_hand_position():
    events = [[StringPosition(0, 8, False)], [StringPosition(1, 7, False)], [StringPosition(1, 5, False)],
              [StringPosition(2, 0, True)], [StringPosition(1, 10, False)]]
    positions = hand_positions(events)
    # The C on the 8th leaves the hand on the 5th (finger 4), the 7 and the 5 follow it; an open string does not move
    # it; the 10 raises it to the 7th.
    assert positions == [5, 5, 5, 5, 7]
    fingers = [finger_for(event[0], position) for event, position in zip(events, positions, strict=True)]
    assert fingers == [4, 3, 1, 0, 4]


@pytest.mark.parametrize(("shape", "fingers"), [
    ([(1, 0), (2, 2), (3, 2), (4, 1), (5, 0)], [0, 2, 3, 1, 0]),  # open A minor
    ([(2, 0), (3, 2), (4, 3), (5, 2)], [0, 1, 3, 2]),  # re mayor
    ([(0, 1), (1, 3), (2, 3), (3, 2), (4, 1), (5, 1)], [1, 3, 4, 2, 1, 1]),  # F with capo
])
def test_the_fingers_of_the_book_chords(shape, fingers):
    places = [StringPosition(string, fret, fret == 0) for string, fret in shape]
    position = hand_positions([places])[0]
    assert event_fingers(places, position) == fingers
