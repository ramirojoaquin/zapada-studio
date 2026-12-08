"""Cuerdas frotadas (posición y dedo), batería (carriles y notación), regla de rango y despachador por familia."""
from itertools import pairwise, product

import pytest

from zapada.instruments.bowed import _event_cost, _transition_cost, assign_bowed, bowed_options, highest_bowed_note
from zapada.instruments.catalog import load_catalog
from zapada.instruments.families import ALGORITHM_BY_FAMILY
from zapada.instruments.model import FAMILIES
from zapada.instruments.notes import format_note, parse_note
from zapada.instruments.percussion import LANES, default_piece_for_lane, load_pieces, piece_for_gm_note
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range

CATALOG = load_catalog()


def test_violin_al_aire_en_la_cuerda_de_sol_es_la_primera_opcion():
    violin = CATALOG.get("violin")
    best = assign_bowed([parse_note("G3")], violin.strings)[0][0]
    assert best.open and best.string == 0


def test_violin_una_nota_se_da_con_posicion_y_dedo():
    options = bowed_options(parse_note("G4"), CATALOG.get("violin").strings)
    assert any(option.position == 1 and option.finger == 3 and option.string == 1 for option in options)


def test_nota_debajo_del_violin_lanza_error():
    with pytest.raises(ValueError, match="no se puede tocar"):
        assign_bowed([parse_note("C3")], CATALOG.get("violin").strings)


def test_la_batería_tiene_las_6_piezas_de_drumsep_en_sus_carriles():
    assert LANES == ("kick", "snare", "toms", "hihat", "ride", "crash")
    assert {piece.lane for piece in load_pieces()} == set(LANES)


def test_una_nota_gm_cae_en_su_carril():
    assert piece_for_gm_note(36).lane == "kick"
    assert piece_for_gm_note(42).lane == "hihat"
    assert piece_for_gm_note(49).lane == "crash"


def test_la_capa_de_traduccion_convierte_una_nota_de_e_drum():
    assert piece_for_gm_note(100) is None
    assert piece_for_gm_note(100, translation={100: 36}).lane == "kick"


def test_cada_carril_tiene_una_pieza_de_notacion():
    for lane in LANES:
        assert default_piece_for_lane(lane).lane == lane


def test_nota_fuera_de_rango_corre_la_octava_y_lo_avisa():
    ukulele = CATALOG.get("ukulele")
    fit = fit_to_range(parse_note("E2"), ukulele.range_low, ukulele.range_high)
    assert fit.adjustment is RangeAdjustment.OCTAVES_SHIFTED
    assert fit.octaves == 2
    assert format_note(fit.midi) == "E4"


def test_nota_que_entra_no_se_mueve():
    fit = fit_to_range(parse_note("A4"), parse_note("C4"), parse_note("C6"))
    assert fit.adjustment is RangeAdjustment.IN_RANGE and fit.midi == parse_note("A4")


def test_rango_sin_octava_que_entre_no_mueve_la_nota():
    fit = fit_to_range(parse_note("C4"), parse_note("E4"), parse_note("G4"))
    assert fit.adjustment is RangeAdjustment.NO_FIT and fit.midi == parse_note("C4")


def test_rango_invertido_lanza_error():
    with pytest.raises(ValueError):
        fit_to_range(60, 70, 60)


def test_cada_familia_tiene_su_algoritmo():
    assert set(ALGORITHM_BY_FAMILY) == set(FAMILIES)
    for family in FAMILIES:
        assert callable(ALGORITHM_BY_FAMILY[family])


@pytest.mark.parametrize(
    ("instrument_id", "events"),
    [
        ("guitar", [[parse_note("E3")], [parse_note("G3"), parse_note("B3")]]),
        ("violin", [[parse_note("G4")], [parse_note("A4")]]),
        ("trumpet-bb", [[parse_note("Bb3")]]),
        ("trombone-tenor", [[parse_note("F3")]]),
        ("alto-sax", [[parse_note("A4")]]),
        ("diatonic-harmonica", [[parse_note("C4")]]),
        ("bandoneon", [[parse_note("E5")]]),
        ("soprano", [[parse_note("C5")]]),
        ("drum-kit", [[36, 42]]),
        ("staff", [[parse_note("C4")]]),
    ],
)
def test_el_despachador_devuelve_un_resultado_por_evento(instrument_id, events):
    result = ALGORITHM_BY_FAMILY[CATALOG.get(instrument_id).family](CATALOG.get(instrument_id), events)
    assert len(result) == len(events)
    assert all(len(event_result) == len(event) for event_result, event in zip(result, events, strict=True))


def _path_cost(path):
    cost = sum(_event_cost(option) for option in path)
    cost += sum(_transition_cost(previous, current) for previous, current in pairwise(path))
    return cost


@pytest.mark.parametrize("melody", [["G4", "A4", "B4", "C5"], ["E5", "F#5", "G#5", "A5"], ["D4", "G4", "E5", "A4"]])
def test_la_programacion_dinamica_da_el_camino_de_menor_costo(melody):
    violin = CATALOG.get("violin")
    midis = [parse_note(name) for name in melody]
    chosen = [ranked[0] for ranked in assign_bowed(midis, violin.strings)]
    candidates = [bowed_options(midi, violin.strings) for midi in midis]
    best_cost = min(_path_cost(path) for path in product(*candidates))
    assert _path_cost(chosen) == pytest.approx(best_cost)


def test_un_pasaje_por_grados_conjuntos_no_cambia_de_posicion_sobre_una_cuerda():
    violin = CATALOG.get("violin")
    midis = [parse_note(name) for name in ("E5", "F#5", "G#5", "A5", "B5")]
    chosen = [ranked[0] for ranked in assign_bowed(midis, violin.strings)]
    assert len({option.string for option in chosen}) == 1
    assert len({option.position for option in chosen if not option.open}) == 1


def test_la_primera_opcion_es_la_elegida_y_las_demas_son_alternativas():
    violin = CATALOG.get("violin")
    midis = [parse_note("G4"), parse_note("A4")]
    ranked = assign_bowed(midis, violin.strings)
    for midi, options in zip(midis, ranked, strict=True):
        assert set(options) == set(bowed_options(midi, violin.strings))
        assert len(options) == len(set(options))


def test_la_posicion_fija_del_violin_elige_esa_posicion_si_la_nota_entra():
    violin = CATALOG.get("violin").strings
    melody = [parse_note(name) for name in ("A4", "B4", "C#5")]
    free = assign_bowed(melody, violin)
    fixed = assign_bowed(melody, violin, fixed_position=3)
    assert all(options[0].position in (0, 1) for options in free)
    assert all(options[0].position in (0, 3) for options in fixed)
    assert any(options[0].position == 3 for options in fixed)
    assert highest_bowed_note(violin) == parse_note("B6")
