"""Roman degrees, simplified chords and suggested capo, over chord symbols."""
from __future__ import annotations

import pytest

from zapada.score import harmony
from zapada.score.harmony import (
    chord_label,
    find_key,
    parse_chord_symbol,
    roman_degree,
    simplified_symbol,
    suggest_capo,
)


def key(label: str) -> harmony.Key:
    found = find_key(label)
    assert found is not None
    return found


def degrees(symbols: str, label: str) -> list[str]:
    return [roman_degree(symbol, key(label)) for symbol in symbols.split()]


def test_the_diatonic_chords_of_a_major_key():
    assert degrees("C Dm Em F G Am Bdim", "C major") == ["I", "ii", "iii", "IV", "V", "vi", "vii°"]


def test_the_diatonic_sevenths_of_a_major_key():
    assert degrees("Cmaj7 Dm7 Em7 Fmaj7 G7 Am7 Bm7b5", "C major") == [
        "Imaj7", "ii7", "iii7", "IVmaj7", "V7", "vi7", "viiø7"]


def test_the_degrees_follow_the_key_and_not_the_letters():
    assert degrees("G C D Em", "G major") == ["I", "IV", "V", "vi"]
    assert degrees("Bb Eb F Gm", "Bb major") == ["I", "IV", "V", "vi"]
    assert degrees("F#m D A E", "A major") == ["vi", "IV", "I", "V"]


def test_the_chords_of_a_minor_key_use_the_natural_minor_as_reference():
    assert degrees("Am Bdim C Dm Em F G", "A minor") == ["i", "ii°", "III", "iv", "v", "VI", "VII"]
    assert degrees("E E7", "A minor") == ["V", "V7"]


def test_borrowed_chords_carry_their_accidental():
    assert degrees("Eb Ab Bb", "C major") == ["bIII", "bVI", "bVII"]
    assert degrees("Db", "C major") == ["bII"]
    assert degrees("Fm", "C major") == ["iv"]


def test_secondary_dominants_name_their_target():
    assert degrees("D7 E7 A7 B7 C7", "C major") == ["V7/V", "V7/vi", "V7/ii", "V7/iii", "V7/IV"]
    assert degrees("D E A", "C major") == ["V/V", "V/vi", "V/ii"]
    assert degrees("D7 F7 Eb7", "C minor") == ["V7/V", "V7/VII", "V7/VI"]


def test_the_dominant_of_the_key_and_the_diatonic_majors_are_not_secondary():
    assert degrees("G7 C F", "C major") == ["V7", "I", "IV"]
    assert degrees("G7 Eb Ab Bb", "C minor") == ["V7", "III", "VI", "VII"]


def test_a_picardy_third_and_a_dorian_fourth_in_minor_are_borrowed_not_secondary():
    assert degrees("C F", "C minor") == ["I", "IV"]


def test_inversions_are_figured():
    assert degrees("C/E C/G G7/B G7/D G7/F", "C major") == ["I6", "I64", "V65", "V43", "V42"]
    assert roman_degree("Am/C", key("C major")) == "vi6"


def test_a_bass_outside_the_chord_follows_a_slash():
    assert roman_degree("C/D", key("C major")) == "I/II"
    assert roman_degree("Cadd9/B", key("C major")) == "Iadd9/VII"


def test_added_tones_in_parentheses_keep_them_after_the_numeral():
    assert roman_degree("Am(add9,11)", key("C major")) == "vi(add9,11)"
    assert roman_degree("G6(add11)/D", key("C major")) == "V6(add11)/II"


def test_extended_and_suspended_chords_keep_their_suffix():
    assert degrees("Gsus4 G9 Dm9 Cmaj9", "C major") == ["Vsus4", "V9", "ii9", "Imaj9"]


def test_without_a_key_or_a_readable_symbol_the_text_is_returned_as_is():
    assert roman_degree("Am", None) == "Am"
    assert roman_degree("N.C.", key("C major")) == "N.C."


@pytest.mark.parametrize(("symbol", "simplified"), [
    ("Cmaj7", "C"), ("G7", "G"), ("Am7", "Am"), ("Bdim", "Bm"), ("Bm7b5", "Bm"), ("Daug", "D"), ("Gsus4", "G"),
    ("C/E", "C"), ("F#m7", "F#m"), ("Bbmaj7", "Bb"), ("Cadd9", "C"), ("Am6", "Am"),
])
def test_simplified_chords_are_major_or_minor_triads(symbol, simplified):
    assert simplified_symbol(symbol) == simplified


def test_simplified_chords_are_spelled_in_the_key():
    assert simplified_symbol("A#7", key("F major")) == "Bb"
    assert simplified_symbol("Bb7", key("B major")) == "A#"


def test_the_label_follows_the_style_and_the_simplification():
    c_major = key("C major")
    assert chord_label("Am7", c_major, "names", False) == "Am7"
    assert chord_label("Am7", c_major, "degrees", False) == "vi7"
    assert chord_label("Am7", c_major, "both", False) == "Am7 · vi7"
    assert chord_label("Am7", c_major, "degrees", True) == "vi"
    assert chord_label("G7/B", c_major, "both", True) == "G · V"
    assert chord_label("Am7", None, "both", False) == "Am7"


def test_a_symbol_is_parsed_into_root_suffix_bass_and_quality():
    assert parse_chord_symbol("F#m7b5/C") == harmony.ChordParts(6, "m7b5", 0, "half-diminished")
    assert parse_chord_symbol("C6/9") == harmony.ChordParts(0, "6/9", None, "major")
    assert parse_chord_symbol("Bbmaj7") == harmony.ChordParts(10, "maj7", None, "major")
    assert parse_chord_symbol("D(no3)") == harmony.ChordParts(2, "(no3)", None, "power")
    assert parse_chord_symbol("x") is None


def test_the_transposed_shape_is_spelled_in_the_target_key():
    assert harmony.transpose_symbol("Bbm7/F", -3, key("G minor")) == "Gm7/D"
    assert harmony.transpose_symbol("F#", -2) == "E"


def capo(progression: str, label: str | None = None):
    return suggest_capo(progression.split(), None if label is None else key(label))


def test_open_chords_need_no_capo():
    suggestion = capo("G C D Em", "G major")
    assert suggestion.fret == 0
    assert suggestion.open_count == suggestion.total_count == 4


def test_a_progression_in_flats_asks_for_the_capo_that_opens_it():
    suggestion = capo("Bb Eb F Gm Eb Bb F Bb", "Bb major")
    assert suggestion.fret == 3
    assert suggestion.shapes == ("G", "C", "D", "Em")
    assert suggestion.open_count == suggestion.total_count == 8


def test_a_barre_progression_in_f_sharp_minor_goes_to_a_capo_with_open_shapes():
    suggestion = capo("F#m D A E", "F# minor")
    assert suggestion.fret == 2
    assert suggestion.shapes == ("Em", "C", "G", "D")


def test_a_tie_between_capos_takes_the_lowest_fret():
    assert capo("C G").fret == 0


def test_chords_that_never_open_get_no_capo_improvement_over_zero_when_all_fail_alike():
    suggestion = capo("Bdim Bdim")
    assert suggestion.fret == 0
    assert suggestion.open_count == 0


def test_the_shapes_of_a_capo_keep_each_chord_once_and_in_order():
    assert capo("A D E A D", "A major").shapes == ("A", "D", "E")


def test_no_readable_chord_gives_no_suggestion():
    assert suggest_capo([]) is None
    assert suggest_capo(["N.C."]) is None
