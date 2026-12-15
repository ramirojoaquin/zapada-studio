"""Stradella bass of the piano accordion (standard 120-bass layout) and the range of its treble keyboard."""
import pytest

from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note
from zapada.instruments.stradella import (
    C_COLUMN,
    COLUMN_COUNT,
    COLUMN_NAMES,
    ROW_BASS,
    ROW_COUNTERBASS,
    ROW_DIMINISHED,
    ROW_MAJOR,
    ROW_MINOR,
    ROW_SEVENTH,
    ROWS,
    StradellaButton,
    assign_stradella,
    column_pitch_class,
    columns_of,
    match_chord,
)


def notes(*names: str) -> list[int]:
    return [parse_note(name) for name in names]


def test_the_treble_keyboard_has_41_keys_from_f3_to_a6():
    accordion = load_catalog().get("piano-accordion")
    assert (accordion.range_low, accordion.range_high) == (parse_note("F3"), parse_note("A6"))
    assert accordion.range_high - accordion.range_low + 1 == 41


def test_the_120_buttons_go_along_the_circle_of_fifths_with_c_in_the_middle():
    assert COLUMN_COUNT * len(ROWS) == 120
    assert COLUMN_NAMES[C_COLUMN] == "C" and C_COLUMN == 9
    assert [COLUMN_NAMES[C_COLUMN + offset] for offset in (-2, -1, 1, 2)] == ["Bb", "F", "G", "D"]
    assert all((column_pitch_class(column + 1) - column_pitch_class(column)) % 12 == 7
               for column in range(COLUMN_COUNT - 1))
    # The outer columns repeat 8 pitch classes (B double flat is A, A sharp is B flat).
    assert columns_of(9) == (0, 12) and columns_of(10) == (7, 19) and columns_of(0) == (C_COLUMN,)


@pytest.mark.parametrize(("row", "sounds"), [
    (ROW_COUNTERBASS, {"E"}), (ROW_BASS, {"C"}), (ROW_MAJOR, {"C", "E", "G"}), (ROW_MINOR, {"C", "Eb", "G"}),
    (ROW_SEVENTH, {"C", "E", "Bb"}), (ROW_DIMINISHED, {"C", "Eb", "A"}),
])
def test_each_row_of_the_c_column_sounds_its_notes(row, sounds):
    button = StradellaButton(row, C_COLUMN)
    assert {parse_note(f"{name}4") % 12 for name in sounds} == set(button.pitch_classes)
    assert button.root_name == "C"


def test_a_low_note_goes_to_the_bass_row_of_its_column():
    [[(button, positions)]] = assign_stradella([notes("C2")])
    assert button == StradellaButton(ROW_BASS, C_COLUMN) and positions == (0,)
    [[(button, _)]] = assign_stradella([notes("G2")])
    assert button == StradellaButton(ROW_BASS, C_COLUMN + 1)


def test_a_third_above_the_previous_bass_goes_to_the_counterbass():
    """After C, the E is the counterbass of C (1.5) rather than the bass of E four columns away."""
    presses = assign_stradella([notes("C2"), notes("E2")])
    assert presses[1][0][0] == StradellaButton(ROW_COUNTERBASS, C_COLUMN)
    far = assign_stradella([notes("A2"), notes("E2")])
    assert far[1][0][0] == StradellaButton(ROW_BASS, COLUMN_NAMES.index("E"))


def test_octaves_of_one_note_are_a_single_bass_button():
    [[(button, positions)]] = assign_stradella([notes("D2", "D3")])
    assert button == StradellaButton(ROW_BASS, COLUMN_NAMES.index("D")) and positions == (0, 1)


@pytest.mark.parametrize(("chord", "row", "root"), [
    (("C3", "E3", "G3"), ROW_MAJOR, "C"),
    (("E3", "G3", "C4"), ROW_MAJOR, "C"),
    (("A3", "C4", "E4"), ROW_MINOR, "A"),
    (("G3", "B3", "F4"), ROW_SEVENTH, "G"),
    (("G3", "B3", "D4", "F4"), ROW_SEVENTH, "G"),
    (("B3", "D4", "Ab4"), ROW_DIMINISHED, "B"),
    (("D3", "F#3"), ROW_MAJOR, "D"),
])
def test_a_chord_goes_to_the_chord_button_of_its_root(chord, row, root):
    [[(button, positions)]] = assign_stradella([notes(*chord)])
    assert button.row == row and button.root_name == root
    assert sorted(positions) == list(range(len(chord)))


def test_a_low_bass_under_a_chord_takes_its_own_button():
    [[(bass, bass_notes), (chord, chord_notes)]] = assign_stradella([notes("C2", "C4", "E4", "G4")])
    assert bass == StradellaButton(ROW_BASS, C_COLUMN) and bass_notes == (0,)
    assert chord == StradellaButton(ROW_MAJOR, C_COLUMN) and chord_notes == (1, 2, 3)
    [[(bass, _), (chord, _)]] = assign_stradella([notes("G2", "C4", "E4", "G4")])
    assert bass.row == ROW_BASS and bass.root_name == "G" and chord == StradellaButton(ROW_MAJOR, C_COLUMN)


def test_notes_that_form_no_chord_are_one_bass_button_each():
    [presses] = assign_stradella([notes("C3", "D3")])
    assert [button.row for button, _ in presses] == [ROW_BASS, ROW_BASS]
    assert sorted(position for _, positions in presses for position in positions) == [0, 1]


def test_every_note_is_played_by_one_button():
    attacks = [notes("F2", "A3", "C4", "F4"), notes("Bb1"), notes("E2", "Ab3", "B3", "D4"), notes("C#3", "G3")]
    for attack, presses in zip(attacks, assign_stradella(attacks), strict=True):
        played = sorted(position for _, positions in presses for position in positions)
        assert played == list(range(len(attack)))
        for button, positions in presses:
            # A chord button stands for the whole chord (it leaves out the fifth of the seventh and diminished).
            if button.is_chord:
                assert button.pitch_classes[0] in {attack[position] % 12 for position in positions}
            else:
                assert all(attack[position] % 12 in button.pitch_classes for position in positions)


def test_the_chord_column_stays_close_to_the_hand():
    """A minor (columns 12) after E (13) is the A column, not the B double flat at the other end."""
    presses = assign_stradella([notes("E2"), notes("A3", "C4", "E4")])
    assert presses[1][0][0] == StradellaButton(ROW_MINOR, 12)
    assert match_chord(notes("C3", "D3")) is None and match_chord(notes("C3")) is None
