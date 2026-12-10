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


def test_simbolo_soplar_positivo_aspirar_negativo():
    assert harmonica_symbol(4, blow=True) == "4"
    assert harmonica_symbol(4, blow=False) == "-4"


@pytest.mark.parametrize("hole", range(1, 11))
def test_richter_en_do_cada_agujero_soplado_y_aspirado(hole):
    blow = parse_note(RICHTER_BLOW[hole - 1])
    draw = parse_note(RICHTER_DRAW[hole - 1])
    assert any(option.hole == hole and option.blow for option in _natural(harmonica_options(blow)))
    assert any(option.hole == hole and not option.blow for option in _natural(harmonica_options(draw)))


def test_richter_sol4_sale_aspirando_el_2_y_soplando_el_3():
    assert [option.symbol for option in harmonica_options(parse_note("G4"))] == ["-2", "3"]


@pytest.mark.parametrize(("hole", "note", "semitones"), DRAW_BENDS)
def test_bendas_aspiradas(hole, note, semitones):
    bends = [option for option in harmonica_options(parse_note(note)) if option.is_bend]
    assert [(option.hole, option.blow, option.bend_semitones) for option in bends] == [(hole, False, semitones)]


@pytest.mark.parametrize(("hole", "note", "semitones"), BLOW_BENDS)
def test_bendas_sopladas(hole, note, semitones):
    bends = [option for option in harmonica_options(parse_note(note)) if option.is_bend]
    assert [(option.hole, option.blow, option.bend_semitones) for option in bends] == [(hole, True, semitones)]


def test_la_tabla_tiene_exactamente_las_bendas_overblows_y_overdraws_de_la_richter():
    layout = load_harmonica_layout(RICHTER_LAYOUT)
    expected = {(hole, "draw", parse_note(note)) for hole, note, _ in DRAW_BENDS}
    expected |= {(hole, "blow", parse_note(note)) for hole, note, _ in BLOW_BENDS}
    expected |= {(hole, "overblow", parse_note(note)) for hole, note in OVERBLOWS}
    expected |= {(hole, "overdraw", parse_note(note)) for hole, note in OVERDRAWS}
    assert {(bend.hole, bend.kind, bend.midi) for bend in layout.bends} == expected


@pytest.mark.parametrize(("hole", "note"), OVERBLOWS)
def test_overblows_apagados_por_defecto_y_avanzados(hole, note):
    midi = parse_note(note)
    assert not any(option.is_advanced for option in harmonica_options(midi))
    advanced = [option for option in harmonica_options(midi, include_advanced=True) if option.is_advanced]
    assert [(option.hole, option.blow, option.overblow) for option in advanced] == [(hole, True, True)]


@pytest.mark.parametrize(("hole", "note"), OVERDRAWS)
def test_overdraws_apagados_por_defecto_y_avanzados(hole, note):
    midi = parse_note(note)
    assert not any(option.is_advanced for option in harmonica_options(midi))
    advanced = [option for option in harmonica_options(midi, include_advanced=True) if option.is_advanced]
    assert [(option.hole, option.blow, option.overdraw) for option in advanced] == [(hole, False, True)]


def test_las_bendas_se_pueden_apagar():
    assert harmonica_options(parse_note("Db4"), include_bends=False) == ()


def test_con_bendas_y_avanzados_la_diatonica_cubre_todo_su_registro_cromatico():
    first, last = parse_note("C4"), parse_note("C7")
    missing = [midi for midi in range(first, last + 1) if not harmonica_options(midi, include_advanced=True)]
    assert missing == []


def test_offset_de_cada_tonalidad_por_el_camino_corto():
    offsets = {key_name: key_offset(key_name) for key_name in KEY_NAMES}
    assert offsets == {
        "C": 0, "G": -5, "D": 2, "A": -3, "E": 4, "B": -1, "F#": 6, "Db": 1, "Ab": -4, "Eb": 3, "Bb": -2, "F": 5,
    }


@pytest.mark.parametrize("key_name", KEY_NAMES)
def test_transposicion_corre_todo_el_mapa_de_la_richter(key_name):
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


def test_armonicas_en_sol_la_bemol_y_fa_sostenido_arrancan_donde_corresponde():
    assert [option.symbol for option in harmonica_options(parse_note("G3"), "G")] == ["1"]
    assert [option.symbol for option in harmonica_options(parse_note("Ab3"), "Ab")] == ["1"]
    assert [option.symbol for option in harmonica_options(parse_note("F#4"), "F#")] == ["1"]


def test_tonalidad_sugerida_cubre_la_melodia_sin_bendas():
    assert suggest_harmonica_key([parse_note(note) for note in ("C4", "E4", "G4", "C5")]) == ("C", 1.0)
    key_name, fraction = suggest_harmonica_key([parse_note(note) for note in ("A3", "C#4", "E4", "A4")])
    assert key_name == "A" and fraction == 1.0


@pytest.mark.parametrize("hole", range(1, 17))
def test_cromatica_16_cada_agujero_soplado_aspirado_y_con_corredera(hole):
    cases = (
        (SOLO_16_BLOW, True, False), (SOLO_16_DRAW, False, False),
        (SOLO_16_SLIDE_BLOW, True, True), (SOLO_16_SLIDE_DRAW, False, True),
    )
    for notes, blow, slide in cases:
        options = harmonica_options(parse_note(notes[hole - 1]), "C", SOLO_16)
        assert any(option.hole == hole and option.blow == blow and option.slide == slide
                   for option in options), notes[hole - 1]


def test_cromatica_16_cubre_cada_semitono_de_do3_a_do_sostenido7_y_nada_mas():
    covered = [midi for midi in range(0, 128) if harmonica_options(midi, "C", SOLO_16)]
    assert covered == list(range(parse_note("C3"), parse_note("C#7") + 1))


def test_cromatica_16_cada_grupo_de_cuatro_agujeros_es_una_octava():
    layout = load_harmonica_layout(SOLO_16)
    assert layout.kind == "chromatic" and len(layout.holes) == 16
    for hole, blow, draw in layout.holes[4:]:
        _, blow_below, draw_below = layout.holes[hole - 5]
        assert (blow - blow_below, draw - draw_below) == (12, 12)


def test_cromatica_no_tiene_bendas_ni_overblows():
    options = harmonica_options(parse_note("C#4"), "C", SOLO_16, include_advanced=True)
    assert options and all(not option.is_bend and not option.is_advanced for option in options)
    assert load_harmonica_layout(SOLO_16).bends == ()


def test_cromatica_12_es_la_16_sin_la_octava_grave():
    layout_12 = load_harmonica_layout(SOLO_12)
    layout_16 = load_harmonica_layout(SOLO_16)
    assert [(blow, draw) for _, blow, draw in layout_12.holes] == [(blow, draw)
                                                                   for _, blow, draw in layout_16.holes[4:]]


@pytest.mark.parametrize("instrument", CATALOG.by_family("harmonica"), ids=lambda instrument: instrument.id)
def test_cada_ficha_de_armonica_usa_una_disposicion_de_su_tipo_y_largo(instrument):
    layout = load_harmonica_layout(instrument.layout)
    assert layout.kind == instrument.harmonica_kind
    assert len(layout.holes) == instrument.holes
    assert instrument.range_low == min(min(blow, draw) for _, blow, draw in layout.holes)
    if instrument.harmonica_kind == "chromatic":
        assert instrument.range_high == max(max(blow, draw) for _, blow, draw in layout.holes) + 1
