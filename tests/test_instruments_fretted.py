"""Cuerdas con trastes (VIS-11): pasajes conocidos y propiedades del camino de menor costo."""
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
    # C3 E3 G3 C4 E4 = x32010: la, re, sol, si, mi (cuerdas 1 a 5 contando desde E2 = 0)
    voicing = _fingered_positions([[parse_note(n) for n in ("C3", "E3", "G3", "C4", "E4")]])[0]
    assert sorted(voicing) == sorted([(1, 3), (2, 2), (3, 0), (4, 1), (5, 0)])


def test_the_loose_strings_come_out_open_even_if_another_string_has_a_fret():
    # Cada cuerda de la afinación suena sola: al aire en lugar de pisada en la cuerda de abajo (re3 = la en el 5).
    placed = [event[0] for event in _fingered_positions([[midi] for midi in STANDARD])]
    assert placed == [(string, 0) for string in range(6)]


def test_the_open_e_minor_chord_uses_the_6_open_strings_except_the_fretted_ones():
    # E2 B2 E3 G3 B3 E4 = 022000: solo la y re se pisan (traste 2); mi, sol, si y mi agudo, al aire.
    voicing = _fingered_positions([[parse_note(n) for n in ("E2", "B2", "E3", "G3", "B3", "E4")]])[0]
    assert sorted(voicing) == sorted([(0, 0), (1, 2), (2, 2), (3, 0), (4, 0), (5, 0)])


def test_in_a_passage_the_open_string_note_wins_over_the_fretted_one_on_the_high_fret():
    # Sol3 entre notas de la 1.ª posición: al aire (cuerda 3), no en el traste 5 de re ni en el 10 de la.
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
    # Con cejilla en el traste 2, la nota de cejilla en la cuerda de mi grave es el traste 2 al aire.
    positions = candidate_positions(parse_note("F#2"), STANDARD, 19, capo=2)
    assert any(position.open and position.fret == 2 for position in positions)


def test_note_off_the_fretboard_raises_an_error():
    with pytest.raises(ValueError, match="fuera del mástil"):
        assign_frets([[parse_note("C1")]], STANDARD, 19)


def test_without_events_there_is_no_assignment():
    assert assign_frets([], STANDARD, 19) == ()


def test_the_chosen_zone_takes_the_fingering_to_that_part_of_the_fretboard():
    """Posición del visor de guitarra: la misma melodía en la 5.ª posición en vez de en la 1.ª."""
    melody = [[parse_note(name)] for name in ("A3", "B3", "C4", "D4")]
    low = _fingered_positions(melody)
    high = [[(note.position.string, note.position.fret) for note in event]
            for event in assign_frets(melody, STANDARD, 19, zone=(5, 8))]
    assert max(fret for event in low for _, fret in event) <= 3
    # Las cuerdas al aire valen en cualquier zona; lo pisado queda entre los trastes 5 y 8.
    assert all(5 <= fret <= 8 for event in high for _, fret in event if fret)
    assert sum(1 for event in high for _, fret in event if fret) >= 3


def test_one_finger_per_fret_from_the_hand_position():
    events = [[StringPosition(0, 8, False)], [StringPosition(1, 7, False)], [StringPosition(1, 5, False)],
              [StringPosition(2, 0, True)], [StringPosition(1, 10, False)]]
    positions = hand_positions(events)
    # El do en el 8 deja la mano en la 5.ª (dedo 4), la sigue el 7 y el 5; al aire no la mueve; el 10 la sube al 7.
    assert positions == [5, 5, 5, 5, 7]
    fingers = [finger_for(event[0], position) for event, position in zip(events, positions, strict=True)]
    assert fingers == [4, 3, 1, 0, 4]


@pytest.mark.parametrize(("shape", "fingers"), [
    ([(1, 0), (2, 2), (3, 2), (4, 1), (5, 0)], [0, 2, 3, 1, 0]),  # la menor abierto
    ([(2, 0), (3, 2), (4, 3), (5, 2)], [0, 1, 3, 2]),  # re mayor
    ([(0, 1), (1, 3), (2, 3), (3, 2), (4, 1), (5, 1)], [1, 3, 4, 2, 1, 1]),  # fa con cejilla
])
def test_the_fingers_of_the_book_chords(shape, fingers):
    places = [StringPosition(string, fret, fret == 0) for string, fret in shape]
    position = hand_positions([places])[0]
    assert event_fingers(places, position) == fingers
