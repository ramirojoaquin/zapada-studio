"""Bowed strings (position and finger), drums (lanes and notation), range rule and per-family dispatcher."""
from itertools import pairwise, product

import pytest

from zapada.instruments.bowed import _event_cost, _transition_cost, assign_bowed, bowed_options, highest_bowed_note
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import format_note, parse_note
from zapada.instruments.percussion import LANES, default_piece_for_lane, load_pieces, piece_for_gm_note
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range

CATALOG = load_catalog()


def test_violin_open_on_the_g_string_is_the_first_option():
    violin = CATALOG.get("violin")
    best = assign_bowed([parse_note("G3")], violin.strings)[0][0]
    assert best.open and best.string == 0


def test_violin_a_note_is_given_with_position_and_finger():
    options = bowed_options(parse_note("G4"), CATALOG.get("violin").strings)
    assert any(option.position == 1 and option.finger == 3 and option.string == 1 for option in options)


def test_note_below_the_violin_raises_an_error():
    with pytest.raises(ValueError, match="cannot be played"):
        assign_bowed([parse_note("C3")], CATALOG.get("violin").strings)


def test_the_drums_have_the_6_drumsep_pieces_in_their_lanes():
    assert LANES == ("kick", "snare", "toms", "hihat", "ride", "crash")
    assert {piece.lane for piece in load_pieces()} == set(LANES)


def test_a_gm_note_falls_in_its_lane():
    assert piece_for_gm_note(36).lane == "kick"
    assert piece_for_gm_note(42).lane == "hihat"
    assert piece_for_gm_note(49).lane == "crash"


def test_the_translation_layer_converts_an_e_drum_note():
    assert piece_for_gm_note(100) is None
    assert piece_for_gm_note(100, translation={100: 36}).lane == "kick"


def test_each_lane_has_a_notation_piece():
    for lane in LANES:
        assert default_piece_for_lane(lane).lane == lane


def test_out_of_range_note_shifts_the_octave_and_says_so():
    ukulele = CATALOG.get("ukulele")
    fit = fit_to_range(parse_note("E2"), ukulele.range_low, ukulele.range_high)
    assert fit.adjustment is RangeAdjustment.OCTAVES_SHIFTED
    assert fit.octaves == 2
    assert format_note(fit.midi) == "E4"


def test_a_note_that_fits_does_not_move():
    fit = fit_to_range(parse_note("A4"), parse_note("C4"), parse_note("C6"))
    assert fit.adjustment is RangeAdjustment.IN_RANGE and fit.midi == parse_note("A4")


def test_range_without_an_octave_that_fits_does_not_move_the_note():
    fit = fit_to_range(parse_note("C4"), parse_note("E4"), parse_note("G4"))
    assert fit.adjustment is RangeAdjustment.NO_FIT and fit.midi == parse_note("C4")


def test_note_one_semitone_above_the_range_moves_down_one_octave():
    fit = fit_to_range(82, 70, 81)
    assert fit.adjustment is RangeAdjustment.OCTAVES_SHIFTED
    assert fit.midi == 70 and fit.octaves == -1


def test_note_eleven_semitones_above_the_range_moves_down_one_octave():
    fit = fit_to_range(92, 70, 81)
    assert fit.adjustment is RangeAdjustment.OCTAVES_SHIFTED
    assert fit.midi == 80 and fit.octaves == -1


def test_note_one_octave_above_the_range_moves_down_one_octave():
    fit = fit_to_range(93, 70, 81)
    assert fit.adjustment is RangeAdjustment.OCTAVES_SHIFTED
    assert fit.midi == 81 and fit.octaves == -1


def test_note_thirteen_semitones_above_the_range_moves_down_two_octaves():
    fit = fit_to_range(94, 70, 81)
    assert fit.adjustment is RangeAdjustment.OCTAVES_SHIFTED
    assert fit.midi == 70 and fit.octaves == -2


def test_note_above_a_range_narrower_than_an_octave_that_no_octave_fits_does_not_move():
    fit = fit_to_range(72, parse_note("E4"), parse_note("G4"))
    assert fit.adjustment is RangeAdjustment.NO_FIT and fit.midi == 72 and fit.octaves == 0


def test_note_above_a_narrow_range_moves_down_when_an_octave_fits():
    fit = fit_to_range(79, parse_note("E4"), parse_note("G4"))
    assert fit.adjustment is RangeAdjustment.OCTAVES_SHIFTED
    assert fit.midi == parse_note("G4") and fit.octaves == -1


def test_inverted_range_raises_error():
    with pytest.raises(ValueError):
        fit_to_range(60, 70, 60)


def _path_cost(path):
    cost = sum(_event_cost(option) for option in path)
    cost += sum(_transition_cost(previous, current) for previous, current in pairwise(path))
    return cost


@pytest.mark.parametrize("melody", [["G4", "A4", "B4", "C5"], ["E5", "F#5", "G#5", "A5"], ["D4", "G4", "E5", "A4"]])
def test_dynamic_programming_gives_the_lowest_cost_path(melody):
    violin = CATALOG.get("violin")
    midis = [parse_note(name) for name in melody]
    chosen = [ranked[0] for ranked in assign_bowed(midis, violin.strings)]
    candidates = [bowed_options(midi, violin.strings) for midi in midis]
    best_cost = min(_path_cost(path) for path in product(*candidates))
    assert _path_cost(chosen) == pytest.approx(best_cost)


def test_a_stepwise_passage_does_not_change_position_on_one_string():
    violin = CATALOG.get("violin")
    midis = [parse_note(name) for name in ("E5", "F#5", "G#5", "A5", "B5")]
    chosen = [ranked[0] for ranked in assign_bowed(midis, violin.strings)]
    assert len({option.string for option in chosen}) == 1
    assert len({option.position for option in chosen if not option.open}) == 1


def test_the_first_option_is_the_chosen_one_and_the_rest_are_alternatives():
    violin = CATALOG.get("violin")
    midis = [parse_note("G4"), parse_note("A4")]
    ranked = assign_bowed(midis, violin.strings)
    for midi, options in zip(midis, ranked, strict=True):
        assert set(options) == set(bowed_options(midi, violin.strings))
        assert len(options) == len(set(options))


def test_the_fixed_violin_position_picks_that_position_if_the_note_fits():
    violin = CATALOG.get("violin").strings
    melody = [parse_note(name) for name in ("A4", "B4", "C#5")]
    free = assign_bowed(melody, violin)
    fixed = assign_bowed(melody, violin, fixed_position=3)
    assert all(options[0].position in (0, 1) for options in free)
    assert all(options[0].position in (0, 3) for options in fixed)
    assert any(options[0].position == 3 for options in fixed)
    assert highest_bowed_note(violin) == parse_note("B6")
