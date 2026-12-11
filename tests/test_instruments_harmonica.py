"""Armónicas: mapa de la diatónica Richter (soplar, aspirar, bendas, overblows y overdraws), transposición a las 12
tonalidades y mapa completo de la cromática de 16 agujeros con corredera."""
import pytest

from zapada.instruments.catalog import load_catalog
from zapada.instruments.harmonica import (
    KEY_NAMES,
    RICHTER_LAYOUT,
    harmonica_options,
    harmonica_symbol,
    key_offset,
    load_harmonica_layout,
    suggest_harmonica_key,
)
from zapada.instruments.notes import parse_note

CATALOG = load_catalog()
SOLO_16 = "harmonica_solo_c16"
SOLO_12 = "harmonica_solo_c12"

RICHTER_BLOW = ("C4", "E4", "G4", "C5", "E5", "G5", "C6", "E6", "G6", "C7")
RICHTER_DRAW = ("D4", "G4", "B4", "D5", "F5", "A5", "B5", "D6", "F6", "A6")
# (agujero, nota, semitonos que baja)
DRAW_BENDS = (
    (1, "Db4", 1), (2, "F#4", 1), (2, "F4", 2), (3, "Bb4", 1), (3, "A4", 2), (3, "Ab4", 3), (4, "Db5", 1),
    (6, "Ab5", 1),
)
BLOW_BENDS = ((8, "Eb6", 1), (9, "F#6", 1), (10, "B6", 1), (10, "Bb6", 2))
OVERBLOWS = ((1, "Eb4"), (4, "Eb5"), (5, "F#5"), (6, "Bb5"))
OVERDRAWS = ((7, "C#6"), (9, "Ab6"), (10, "C#7"))

SOLO_16_BLOW = ("C3", "E3", "G3", "C4", "C4", "E4", "G4", "C5", "C5", "E5", "G5", "C6", "C6", "E6", "G6", "C7")
SOLO_16_DRAW = ("D3", "F3", "A3", "B3", "D4", "F4", "A4", "B4", "D5", "F5", "A5", "B5", "D6", "F6", "A6", "B6")
SOLO_16_SLIDE_BLOW = (
    "C#3", "F3", "G#3", "C#4", "C#4", "F4", "G#4", "C#5", "C#5", "F5", "G#5", "C#6", "C#6", "F6", "G#6", "C#7",
)
SOLO_16_SLIDE_DRAW = (
    "D#3", "F#3", "A#3", "C4", "D#4", "F#4", "A#4", "C5", "D#5", "F#5", "A#5", "C6", "D#6", "F#6", "A#6", "C7",
)


def _natural(options):
    return [option for option in options if not option.is_bend and not option.is_advanced]


def test_symbol_blow_positive_draw_negative():
    assert harmonica_symbol(4, blow=True) == "4"
    assert harmonica_symbol(4, blow=False) == "-4"


@pytest.mark.parametrize("hole", range(1, 11))
def test_richter_in_c_each_hole_blown_and_drawn(hole):
    blow = parse_note(RICHTER_BLOW[hole - 1])
    draw = parse_note(RICHTER_DRAW[hole - 1])
    assert any(option.hole == hole and option.blow for option in _natural(harmonica_options(blow)))
    assert any(option.hole == hole and not option.blow for option in _natural(harmonica_options(draw)))


def test_richter_g4_comes_from_drawing_the_2_and_blowing_the_3():
    assert [option.symbol for option in harmonica_options(parse_note("G4"))] == ["-2", "3"]


@pytest.mark.parametrize(("hole", "note", "semitones"), DRAW_BENDS)
def test_draw_bends(hole, note, semitones):
    bends = [option for option in harmonica_options(parse_note(note)) if option.is_bend]
    assert [(option.hole, option.blow, option.bend_semitones) for option in bends] == [(hole, False, semitones)]


@pytest.mark.parametrize(("hole", "note", "semitones"), BLOW_BENDS)
def test_blow_bends(hole, note, semitones):
    bends = [option for option in harmonica_options(parse_note(note)) if option.is_bend]
    assert [(option.hole, option.blow, option.bend_semitones) for option in bends] == [(hole, True, semitones)]


def test_the_table_has_exactly_the_bends_overblows_and_overdraws_of_the_richter():
    layout = load_harmonica_layout(RICHTER_LAYOUT)
    expected = {(hole, "draw", parse_note(note)) for hole, note, _ in DRAW_BENDS}
    expected |= {(hole, "blow", parse_note(note)) for hole, note, _ in BLOW_BENDS}
    expected |= {(hole, "overblow", parse_note(note)) for hole, note in OVERBLOWS}
    expected |= {(hole, "overdraw", parse_note(note)) for hole, note in OVERDRAWS}
    assert {(bend.hole, bend.kind, bend.midi) for bend in layout.bends} == expected


@pytest.mark.parametrize(("hole", "note"), OVERBLOWS)
def test_overblows_off_by_default_and_advanced(hole, note):
    midi = parse_note(note)
    assert not any(option.is_advanced for option in harmonica_options(midi))
    advanced = [option for option in harmonica_options(midi, include_advanced=True) if option.is_advanced]
    assert [(option.hole, option.blow, option.overblow) for option in advanced] == [(hole, True, True)]


@pytest.mark.parametrize(("hole", "note"), OVERDRAWS)
def test_overdraws_off_by_default_and_advanced(hole, note):
    midi = parse_note(note)
    assert not any(option.is_advanced for option in harmonica_options(midi))
    advanced = [option for option in harmonica_options(midi, include_advanced=True) if option.is_advanced]
    assert [(option.hole, option.blow, option.overdraw) for option in advanced] == [(hole, False, True)]


def test_the_bends_can_be_turned_off():
    assert harmonica_options(parse_note("Db4"), include_bends=False) == ()


def test_with_bends_and_advanced_the_diatonic_covers_its_whole_chromatic_range():
    first, last = parse_note("C4"), parse_note("C7")
    missing = [midi for midi in range(first, last + 1) if not harmonica_options(midi, include_advanced=True)]
    assert missing == []


def test_offset_of_each_key_by_the_short_path():
    offsets = {key_name: key_offset(key_name) for key_name in KEY_NAMES}
    assert offsets == {
        "C": 0, "G": -5, "D": 2, "A": -3, "E": 4, "B": -1, "F#": 6, "Db": 1, "Ab": -4, "Eb": 3, "Bb": -2, "F": 5,
    }


@pytest.mark.parametrize("key_name", KEY_NAMES)
def test_transposition_shifts_the_whole_richter_map(key_name):
    offset = key_offset(key_name)
    for hole in range(1, 11):
        blow = parse_note(RICHTER_BLOW[hole - 1]) + offset
        draw = parse_note(RICHTER_DRAW[hole - 1]) + offset
        assert any(option.hole == hole and option.blow for option in _natural(harmonica_options(blow, key_name)))
        assert any(option.hole == hole and not option.blow for option in _natural(harmonica_options(draw, key_name)))
    for hole, note, semitones in DRAW_BENDS + BLOW_BENDS:
        bends = [option for option in harmonica_options(parse_note(note) + offset, key_name) if option.is_bend]
        assert [(option.hole, option.bend_semitones) for option in bends] == [(hole, semitones)]
    for hole, note in OVERBLOWS + OVERDRAWS:
        options = harmonica_options(parse_note(note) + offset, key_name, include_advanced=True)
        assert [option.hole for option in options if option.is_advanced] == [hole]


def test_harmonicas_in_g_flat_and_f_sharp_start_where_they_should():
    assert [option.symbol for option in harmonica_options(parse_note("G3"), "G")] == ["1"]
    assert [option.symbol for option in harmonica_options(parse_note("Ab3"), "Ab")] == ["1"]
    assert [option.symbol for option in harmonica_options(parse_note("F#4"), "F#")] == ["1"]


def test_suggested_key_covers_the_melody_without_bends():
    assert suggest_harmonica_key([parse_note(note) for note in ("C4", "E4", "G4", "C5")]) == ("C", 1.0)
    key_name, fraction = suggest_harmonica_key([parse_note(note) for note in ("A3", "C#4", "E4", "A4")])
    assert key_name == "A" and fraction == 1.0


@pytest.mark.parametrize("hole", range(1, 17))
def test_chromatic_16_each_hole_blown_drawn_and_with_slide(hole):
    cases = (
        (SOLO_16_BLOW, True, False), (SOLO_16_DRAW, False, False),
        (SOLO_16_SLIDE_BLOW, True, True), (SOLO_16_SLIDE_DRAW, False, True),
    )
    for notes, blow, slide in cases:
        options = harmonica_options(parse_note(notes[hole - 1]), "C", SOLO_16)
        assert any(option.hole == hole and option.blow == blow and option.slide == slide
                   for option in options), notes[hole - 1]


def test_chromatic_16_covers_every_semitone_from_c3_to_c_sharp_7_and_nothing_else():
    covered = [midi for midi in range(0, 128) if harmonica_options(midi, "C", SOLO_16)]
    assert covered == list(range(parse_note("C3"), parse_note("C#7") + 1))


def test_chromatic_16_each_group_of_four_holes_is_an_octave():
    layout = load_harmonica_layout(SOLO_16)
    assert layout.kind == "chromatic" and len(layout.holes) == 16
    for hole, blow, draw in layout.holes[4:]:
        _, blow_below, draw_below = layout.holes[hole - 5]
        assert (blow - blow_below, draw - draw_below) == (12, 12)


def test_chromatic_has_no_bends_or_overblows():
    options = harmonica_options(parse_note("C#4"), "C", SOLO_16, include_advanced=True)
    assert options and all(not option.is_bend and not option.is_advanced for option in options)
    assert load_harmonica_layout(SOLO_16).bends == ()


def test_chromatic_12_is_the_16_without_the_low_octave():
    layout_12 = load_harmonica_layout(SOLO_12)
    layout_16 = load_harmonica_layout(SOLO_16)
    assert [(blow, draw) for _, blow, draw in layout_12.holes] == [(blow, draw)
                                                                   for _, blow, draw in layout_16.holes[4:]]


@pytest.mark.parametrize("instrument", CATALOG.by_family("harmonica"), ids=lambda instrument: instrument.id)
def test_each_harmonica_profile_uses_a_layout_of_its_type_and_length(instrument):
    layout = load_harmonica_layout(instrument.layout)
    assert layout.kind == instrument.harmonica_kind
    assert len(layout.holes) == instrument.holes
    assert instrument.range_low == min(min(blow, draw) for _, blow, draw in layout.holes)
    if instrument.harmonica_kind == "chromatic":
        assert instrument.range_high == max(max(blow, draw) for _, blow, draw in layout.holes) + 1
