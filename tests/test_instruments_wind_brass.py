"""Metales (pistones y vara), maderas (transposición y sugerencia de saxo) y armónica (agujero, sentido, tonalidad)."""
import pytest

from zapada.instruments.brass import piston_fingerings, slide_fingerings
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note
from zapada.instruments.woodwind import TIMBRE_WEIGHT, suggest_saxophones, written_from_sounding

CATALOG = load_catalog()
TRUMPET_BASE = parse_note("Bb3")  # segundo armónico del tubo abierto de la trompeta en Sib
TROMBONE_BASE = parse_note("Bb2")


def test_b_flat_trumpet_open_plays_the_second_harmonic_as_written_c():
    # Do escrito abierto = Sib sonoro: el segundo armónico, sin pistones.
    best = piston_fingerings(parse_note("Bb3"), TRUMPET_BASE, 3)[0]
    assert best.valves == () and best.partial == 2 and best.error_semitones == 0


def test_trumpet_b_flat_fourth_harmonic_without_valves():
    best = piston_fingerings(parse_note("Bb4"), TRUMPET_BASE, 3)[0]
    assert best.valves == () and best.partial == 4


def test_trumpet_d_fifth_harmonic_without_valves():
    best = piston_fingerings(parse_note("D5"), TRUMPET_BASE, 3)[0]
    assert best.valves == () and best.partial == 5 and abs(best.error_semitones) <= 0.5


def test_with_valves_there_are_alternatives_with_more_than_one_valve():
    options = piston_fingerings(parse_note("A3"), TRUMPET_BASE, 3)
    assert options and all(len(option.valves) >= 1 for option in options)


def test_trombone_seventh_position_lowers_six_semitones():
    best = slide_fingerings(parse_note("E2"), TROMBONE_BASE)[0]
    assert best.slide_position == 7 and best.partial == 2


def test_trombone_first_position_with_the_third_harmonic():
    best = slide_fingerings(parse_note("F3"), TROMBONE_BASE)[0]
    assert best.slide_position == 1 and best.partial == 3


def test_clarinet_in_b_flat_sounds_a_tone_below_written():
    clarinet = CATALOG.get("clarinet-bb")
    assert written_from_sounding(clarinet, parse_note("Bb3")) == parse_note("C4")


def test_the_sax_suggestion_prefers_the_one_that_fits_without_shifting_octaves():
    saxophones = CATALOG.by_family("woodwind")
    saxophones = [instrument for instrument in saxophones if instrument.id.endswith("-sax")]
    melody = [parse_note(note) for note in ("A4", "B4", "C5", "D5", "E5")]
    suggestions = suggest_saxophones(melody, saxophones)
    assert suggestions[0].fraction_in_range == 1.0
    assert suggestions[0].octaves_shifted == 0


def test_the_timbre_score_adds_its_weight_to_the_register():
    saxophones = [instrument for instrument in CATALOG.by_family("woodwind") if instrument.id.endswith("-sax")]
    melody = [parse_note(note) for note in ("A4", "B4", "C5", "D5", "E5")]
    without = {item.instrument_id: item.score for item in suggest_saxophones(melody, saxophones)}
    favored = "tenor-sax"
    with_timbre = {
        item.instrument_id: item.score
        for item in suggest_saxophones(melody, saxophones,
                                       timbre_score=lambda identifier: 1.0 if identifier == favored else 0.0)
    }
    assert with_timbre[favored] - without[favored] == pytest.approx(TIMBRE_WEIGHT)
    assert with_timbre["alto-sax"] == pytest.approx(without["alto-sax"])


def test_euphonium_fourth_valve_gives_the_low_pedal_f1():
    # Bb2 es el segundo armónico; el primero (Bb1) bajado 5 semitonos por el cuarto pistón da F1.
    best = piston_fingerings(parse_note("F1"), parse_note("Bb2"), 4)[0]
    assert best.valves == (4,) and best.partial == 1 and not best.trigger


def test_tuba_fourth_valve_gives_the_low_pedal_g0():
    # C2 es el segundo armónico; el primero (C1) bajado 5 semitonos por el cuarto pistón da G0.
    best = piston_fingerings(parse_note("G0"), parse_note("C2"), 4)[0]
    assert best.valves == (4,) and best.partial == 1


def test_double_horn_uses_the_trigger_for_the_b_flat_series():
    horn_f = parse_note("F3")
    trigger_base = parse_note("Bb3")
    best = piston_fingerings(parse_note("Bb3"), horn_f, 3, trigger_base=trigger_base)[0]
    assert best.trigger and best.valves == () and best.partial == 2


def test_double_horn_without_trigger_does_not_offer_the_b_flat_series():
    options = piston_fingerings(parse_note("Bb3"), parse_note("F3"), 3)
    assert options and all(not option.trigger for option in options)


def test_the_trumpet_presses_1_2_and_leaves_the_3_only_as_an_alternate():
    """La escrita La4 en la trompeta en Sib (suena Sol4): 1-2 primero, el 3 solo como alterna."""
    options = piston_fingerings(parse_note("G4"), parse_note("Bb3"), 3)
    assert options[0].valves == (1, 2) and options[0].partial == 4
    assert (3,) in [option.valves for option in options[1:]]
