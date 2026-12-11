"""142-voice bandoneon (VIS-23): complete layout and regression against the prototype phrase."""
import pytest

from zapada.instruments.bandoneon import assign_bandoneon, load_layout
from zapada.instruments.notes import parse_note

# Sample tango phrase of the prototype (viewers_more.py, BANDONEON_PHRASE), at real pitch.
PROTOTYPE_PHRASE = ["E5", "D5", "C5", "A4", "G#4", "A4", "B4", "C5", "D5", "E5", "F5", "E5", "E3", "D#2", "E2"]
# Suggested by the prototype: (hand, button, direction) for each note of the phrase.
PROTOTYPE_PATH = [
    ("right", 36, "open"), ("right", 27, "open"), ("right", 31, "open"), ("right", 25, "open"), ("right", 15, "open"),
    ("right", 25, "open"), ("right", 21, "open"), ("right", 31, "open"), ("right", 27, "open"), ("right", 36, "open"),
    ("right", 14, "open"), ("right", 36, "open"), ("left", 3, "open"), ("left", 29, "open"), ("left", 2, "open"),
]


def test_the_layout_has_142_voices_on_71_buttons():
    layout = load_layout()
    assert len(layout) == 71
    assert sum(1 for button in layout if button.hand == "right") == 38
    assert sum(1 for button in layout if button.hand == "left") == 33


def test_the_tango_phrase_gives_the_same_path_as_the_prototype():
    choices = assign_bandoneon([parse_note(note) for note in PROTOTYPE_PHRASE])
    path = [(choice.chosen.hand, choice.chosen.number, choice.chosen.direction) for choice in choices]
    assert path == PROTOTYPE_PATH


def test_each_choice_brings_alternatives_in_the_same_direction_and_the_other():
    choices = assign_bandoneon([parse_note("E5")])
    choice = choices[0]
    assert all(candidate.direction == choice.chosen.direction for candidate in choice.same_direction)
    assert all(candidate.direction != choice.chosen.direction for candidate in choice.other_direction)
    assert choice.chosen not in choice.same_direction + choice.other_direction


def test_a_note_outside_the_layout_raises_an_error():
    with pytest.raises(ValueError, match="does not exist on the 142-voice bandoneon"):
        assign_bandoneon([parse_note("C8")])


def test_empty_sequence_gives_no_choice():
    assert assign_bandoneon([]) == ()
