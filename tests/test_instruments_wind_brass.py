"""Metales (pistones y vara), maderas (transposición y sugerencia de saxo) y armónica (agujero, sentido, tonalidad)."""
import pytest

from zapada.instruments.brass import piston_fingerings, slide_fingerings
from zapada.instruments.catalog import load_catalog
from zapada.instruments.harmonica import harmonica_options, harmonica_symbol, key_offset, suggest_harmonica_key
from zapada.instruments.notes import parse_note
from zapada.instruments.woodwind import TIMBRE_WEIGHT, sounding_from_written, suggest_saxophones, written_from_sounding

CATALOG = load_catalog()
TRUMPET_BASE = parse_note("Bb3")  # segundo armónico del tubo abierto de la trompeta en Sib
TROMBONE_BASE = parse_note("Bb2")


def test_trompeta_en_sib_al_aire_toca_el_segundo_armonico_como_la_do_escrita():
    # Do escrito abierto = Sib sonoro: el segundo armónico, sin pistones.
    best = piston_fingerings(parse_note("Bb3"), TRUMPET_BASE, 3)[0]
    assert best.valves == () and best.partial == 2 and best.error_semitones == 0


def test_trompeta_sib_cuarto_armonico_sin_pistones():
    best = piston_fingerings(parse_note("Bb4"), TRUMPET_BASE, 3)[0]
    assert best.valves == () and best.partial == 4


def test_trompeta_re_quinto_armonico_sin_pistones():
    best = piston_fingerings(parse_note("D5"), TRUMPET_BASE, 3)[0]
    assert best.valves == () and best.partial == 5 and abs(best.error_semitones) <= 0.5


def test_con_pistones_hay_alternativas_con_mas_de_un_pistón():
    options = piston_fingerings(parse_note("A3"), TRUMPET_BASE, 3)
    assert options and all(len(option.valves) >= 1 for option in options)


def test_trombon_septima_posicion_baja_seis_semitonos():
    best = slide_fingerings(parse_note("E2"), TROMBONE_BASE)[0]
    assert best.slide_position == 7 and best.partial == 2


def test_trombon_primera_posicion_con_el_tercer_armonico():
    best = slide_fingerings(parse_note("F3"), TROMBONE_BASE)[0]
    assert best.slide_position == 1 and best.partial == 3


def test_clarinete_en_sib_suena_un_tono_abajo_de_lo_escrito():
    clarinet = CATALOG.get("clarinet-bb")
    assert sounding_from_written(clarinet, parse_note("C4")) == parse_note("Bb3")
    assert written_from_sounding(clarinet, parse_note("Bb3")) == parse_note("C4")


def test_la_sugerencia_de_saxo_prefiere_el_que_entra_sin_correr_octavas():
    saxophones = CATALOG.by_family("woodwind")
    saxophones = [instrument for instrument in saxophones if instrument.id.endswith("-sax")]
    melody = [parse_note(note) for note in ("A4", "B4", "C5", "D5", "E5")]
    suggestions = suggest_saxophones(melody, saxophones)
    assert suggestions[0].fraction_in_range == 1.0
    assert suggestions[0].octaves_shifted == 0


def test_el_puntaje_de_timbre_suma_su_peso_al_registro():
    saxophones = [instrument for instrument in CATALOG.by_family("woodwind") if instrument.id.endswith("-sax")]
    melody = [parse_note(note) for note in ("A4", "B4", "C5", "D5", "E5")]
    without = {item.instrument_id: item.score for item in suggest_saxophones(melody, saxophones)}
    favored = "tenor-sax"
    with_timbre = {
        item.instrument_id: item.score
        for item in suggest_saxophones(melody, saxophones, timbre_score=lambda identifier: 1.0 if identifier == favored else 0.0)
    }
    assert with_timbre[favored] - without[favored] == pytest.approx(TIMBRE_WEIGHT)
    assert with_timbre["alto-sax"] == pytest.approx(without["alto-sax"])


def test_armonica_diatonica_en_do_soplar_y_aspirar():
    assert harmonica_symbol(1, blow=True) == "1"
    assert harmonica_symbol(1, blow=False) == "-1"
    assert [option.symbol for option in harmonica_options(parse_note("C4"), "C", "diatonic")] == ["1"]
    assert [option.symbol for option in harmonica_options(parse_note("D4"), "C", "diatonic")] == ["-1"]
    assert [option.symbol for option in harmonica_options(parse_note("G4"), "C", "diatonic")] == ["-2", "3"]


def test_armonica_en_sol_corre_cinco_semitonos_por_el_camino_corto():
    assert key_offset("G") == -5
    assert [option.hole for option in harmonica_options(parse_note("G3"), "G", "diatonic")] == [1]


def test_cromatica_usa_la_palanca_para_el_semitono_de_mas():
    options = harmonica_options(parse_note("C#4"), "C", "chromatic")
    assert any(option.slide and option.hole == 1 and option.blow for option in options)
    assert harmonica_options(parse_note("C#4"), "C", "diatonic", include_bends=False) == ()


def test_tonalidad_sugerida_cubre_la_melodia_sin_bendas():
    key_name, fraction = suggest_harmonica_key([parse_note(note) for note in ("C4", "E4", "G4", "C5")])
    assert key_name == "C" and fraction == 1.0


def test_euphonium_cuarto_pistón_da_el_pedal_grave_F1():
    # Bb2 es el segundo armónico; el primero (Bb1) bajado 5 semitonos por el cuarto pistón da F1.
    best = piston_fingerings(parse_note("F1"), parse_note("Bb2"), 4)[0]
    assert best.valves == (4,) and best.partial == 1 and not best.trigger


def test_tuba_cuarto_pistón_da_el_pedal_grave_G0():
    # C2 es el segundo armónico; el primero (C1) bajado 5 semitonos por el cuarto pistón da G0.
    best = piston_fingerings(parse_note("G0"), parse_note("C2"), 4)[0]
    assert best.valves == (4,) and best.partial == 1


def test_corno_doble_usa_el_gatillo_para_la_serie_de_sib():
    horn_f = parse_note("F3")
    trigger_base = parse_note("Bb3")
    best = piston_fingerings(parse_note("Bb3"), horn_f, 3, trigger_base=trigger_base)[0]
    assert best.trigger and best.valves == () and best.partial == 2


def test_corno_doble_sin_gatillo_no_ofrece_la_serie_de_sib():
    options = piston_fingerings(parse_note("Bb3"), parse_note("F3"), 3)
    assert options and all(not option.trigger for option in options)


def test_benda_de_aspirar_del_agujero_1_da_do_sostenido():
    options = harmonica_options(parse_note("C#4"), "C", "diatonic")
    assert [(option.hole, option.blow, option.bend) for option in options] == [(1, False, True)]


def test_benda_de_soplar_de_la_octava_alta_se_marca_como_benda():
    options = harmonica_options(parse_note("F#6"), "C", "diatonic")
    assert [(option.hole, option.blow, option.bend) for option in options] == [(10, True, True)]


def test_las_bendas_se_pueden_apagar():
    assert harmonica_options(parse_note("C#4"), "C", "diatonic", include_bends=False) == ()


def test_los_overblows_estan_apagados_por_defecto():
    assert harmonica_options(parse_note("C#4"), "C", "diatonic", include_overblows=False)[0].overblow is False
    overblow = [option for option in harmonica_options(parse_note("C#4"), "C", "diatonic", include_overblows=True) if option.overblow]
    assert [(option.hole, option.blow) for option in overblow] == [(1, True)]


def test_la_cromatica_no_tiene_bendas_modeladas():
    assert all(not option.bend for option in harmonica_options(parse_note("C#4"), "C", "chromatic"))
