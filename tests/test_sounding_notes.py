"""Which notes are shown on the fixed staff: those that sound, with a 0.1 s tail and at least their minimum figure (a
sixteenth), and in an audio transcription without the nearly inaudible ones while others sound."""
import pytest

from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HAND_UNKNOWN, HandNoteIndex
from zapada.app.viewers.sounding_notes import (
    DEFAULT_MINIMUM_FIGURE_SECONDS,
    RELEASE_HOLD_SECONDS,
    TRANSCRIBED_SOURCES,
    find_held_notes,
    find_pedal_start,
    find_sounding_notes,
    minimum_figure_seconds,
    sort_pedal_spans,
)


def make_index(*notes):
    return HandNoteIndex([{"pitch": pitch, "start": start, "end": end, "velocity": velocity, "hand": hand}
                          for pitch, start, end, velocity, hand in notes])


def test_returns_pitch_and_hand_of_sounding_notes_sorted():
    index = make_index((67, 1.0, 2.0, 80, "R"), (48, 0.5, 2.5, 80, "L"), (60, 3.0, 4.0, 80, "R"))
    assert find_sounding_notes(index, 1.5, False) == ((48, HAND_LEFT), (67, HAND_RIGHT))
    assert find_sounding_notes(index, 2.8, False) == ()
    assert find_sounding_notes(index, 3.5, False) == ((60, HAND_RIGHT),)


def test_unknown_hand_is_kept_as_unknown():
    index = make_index((60, 0.0, 1.0, 80, None))
    assert find_sounding_notes(index, 0.5, False) == ((60, HAND_UNKNOWN),)


def test_a_note_lingers_for_the_release_hold():
    index = make_index((60, 0.0, 1.0, 80, "R"))
    assert find_sounding_notes(index, 1.0 + RELEASE_HOLD_SECONDS / 2, False) == ((60, HAND_RIGHT),)
    assert find_sounding_notes(index, 1.0 + RELEASE_HOLD_SECONDS * 3, False) == ()


def test_before_the_first_note_nothing_sounds():
    assert find_sounding_notes(make_index((60, 1.0, 2.0, 80, "R")), 0.2, False) == ()


def test_repeated_pitches_are_listed_once():
    index = make_index((60, 0.0, 1.0, 80, "R"), (60, 0.5, 1.5, 80, "R"))
    assert find_sounding_notes(index, 0.8, False) == ((60, HAND_RIGHT),)


def test_a_very_short_transcribed_note_lasts_its_minimum_figure_on_the_staff():
    """A staccato chord of a band work (notes of 33 to 48 ms): it is seen for a sixteenth plus the tail, like
    the keyboard lights it, instead of being lost."""
    index = make_index((67, 1.0, 1.033, 90, None), (70, 1.0, 1.048, 90, None), (76, 1.0, 1.048, 93, None))
    chord = ((67, HAND_UNKNOWN), (70, HAND_UNKNOWN), (76, HAND_UNKNOWN))
    for is_transcribed in (True, False):
        assert find_sounding_notes(index, 1.01, is_transcribed) == chord
        assert find_sounding_notes(index, 1.0 + DEFAULT_MINIMUM_FIGURE_SECONDS + RELEASE_HOLD_SECONDS / 2,
                                   is_transcribed) == chord
        assert find_sounding_notes(index, 1.0 + DEFAULT_MINIMUM_FIGURE_SECONDS + RELEASE_HOLD_SECONDS * 1.5,
                                   is_transcribed) == ()
    assert find_sounding_notes(index, 1.3, True, minimum_seconds=0.25) == chord


def test_a_long_note_is_not_stretched_by_the_minimum_figure():
    index = make_index((60, 0.0, 1.0, 80, "R"))
    assert find_sounding_notes(index, 1.0 + RELEASE_HOLD_SECONDS * 3, True, minimum_seconds=0.5) == ()


def test_transcribed_audio_drops_known_very_soft_notes_but_keeps_unknown_velocity():
    index = make_index((60, 0.0, 1.0, 5, "R"), (64, 0.0, 1.0, None, "R"), (67, 0.0, 1.0, 60, "R"))
    assert find_sounding_notes(index, 0.5, True) == ((64, HAND_RIGHT), (67, HAND_RIGHT))
    assert find_sounding_notes(index, 0.5, False) == ((60, HAND_RIGHT), (64, HAND_RIGHT), (67, HAND_RIGHT))


def test_very_soft_transcribed_notes_show_when_nothing_else_sounds():
    """The staff never says "No notes" while the keyboard lights notes."""
    index = make_index((60, 0.0, 1.0, 5, "R"), (64, 2.0, 3.0, 8, "L"))
    assert find_sounding_notes(index, 0.5, True) == ((60, HAND_RIGHT),)
    assert find_sounding_notes(index, 2.5, True) == ((64, HAND_LEFT),)


def test_the_minimum_figure_is_a_sixteenth_at_the_tempo_of_the_work():
    assert minimum_figure_seconds([0.0, 0.6, 1.2, 1.8, 2.5]) == pytest.approx(0.15)
    assert minimum_figure_seconds([]) == DEFAULT_MINIMUM_FIGURE_SECONDS == 0.125
    assert minimum_figure_seconds([1.0]) == DEFAULT_MINIMUM_FIGURE_SECONDS


def test_audio_and_separated_piano_count_as_transcribed():
    assert frozenset({"audio", "piano-stem"}) == TRANSCRIBED_SOURCES


ARPEGGIO = ((45, 1.0, 1.3, 80, "L"), (52, 1.3, 1.6, 80, "L"), (57, 1.6, 1.9, 80, "L"), (64, 1.9, 2.6, 80, "R"))


def test_with_the_pedal_up_nothing_is_held():
    index = make_index(*ARPEGGIO)
    assert find_held_notes(index, (), 2.2, False) == ()
    assert find_held_notes(index, sort_pedal_spans([{"start": 0.0, "end": 1.95}]), 2.2, False) == ()


def test_the_pedal_holds_the_released_notes_of_an_arpeggio():
    index = make_index(*ARPEGGIO)
    spans = sort_pedal_spans([{"start": 0.9, "end": 3.0}])
    assert find_sounding_notes(index, 2.2, False) == ((64, HAND_RIGHT),)
    assert find_held_notes(index, spans, 2.2, False) == ((45, HAND_LEFT), (52, HAND_LEFT), (57, HAND_LEFT))
    assert find_held_notes(index, spans, 3.2, False) == ()


def test_a_note_in_its_release_hold_still_counts_as_sounding_not_held():
    index = make_index(*ARPEGGIO)
    spans = sort_pedal_spans([{"start": 0.9, "end": 3.0}])
    assert find_held_notes(index, spans, 1.9 + RELEASE_HOLD_SECONDS / 2, False) == ((45, HAND_LEFT), (52, HAND_LEFT))


def test_pressing_the_pedal_again_clears_the_older_notes():
    index = make_index(*ARPEGGIO)
    spans = sort_pedal_spans([{"start": 1.4, "end": 3.0}, {"start": 0.9, "end": 1.35}])
    assert find_pedal_start(spans, 2.2) == 1.4
    assert find_held_notes(index, spans, 2.2, False) == ((57, HAND_LEFT),)


def test_a_held_pitch_played_again_is_listed_as_sounding_only():
    index = make_index((60, 0.0, 0.5, 80, "R"), (60, 1.0, 2.0, 80, "R"))
    spans = sort_pedal_spans([{"start": 0.0, "end": 3.0}])
    assert find_held_notes(index, spans, 1.5, False) == ()


def test_a_very_short_note_is_held_by_the_pedal_after_its_minimum_figure():
    index = make_index((60, 1.0, 1.03, 80, "R"), (64, 1.0, 1.5, 80, "R"))
    spans = sort_pedal_spans([{"start": 0.5, "end": 3.0}])
    assert find_held_notes(index, spans, 1.0 + DEFAULT_MINIMUM_FIGURE_SECONDS + RELEASE_HOLD_SECONDS / 2, True) == ()
    assert find_held_notes(index, spans, 2.0, True) == ((60, HAND_RIGHT), (64, HAND_RIGHT))


def test_transcribed_soft_noise_is_not_held_beside_a_real_note():
    index = make_index((60, 1.0, 1.3, 5, "R"), (64, 1.0, 1.5, 80, "R"))
    spans = sort_pedal_spans([{"start": 0.5, "end": 3.0}])
    assert find_held_notes(index, spans, 2.0, True) == ((64, HAND_RIGHT),)


def test_pedal_start_is_none_outside_the_spans():
    spans = sort_pedal_spans([{"start": 1.0, "end": 2.0}])
    assert find_pedal_start(spans, 0.5) is None
    assert find_pedal_start(spans, 1.0) == 1.0
    assert find_pedal_start(spans, 2.0) is None
