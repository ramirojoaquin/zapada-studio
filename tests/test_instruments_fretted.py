"""Cuerdas con trastes (VIS-11): pasajes conocidos y propiedades del camino de menor costo."""
import pytest

from zapada.instruments.catalog import load_catalog
from zapada.instruments.fretted import assign_frets, candidate_positions
from zapada.instruments.notes import parse_note

STANDARD = load_catalog().get("guitar").strings  # E2 A2 D3 G3 B3 E4


def _fingered_positions(groups, tuning=STANDARD, max_fret=19, capo=0):
    return [[(note.position.string, note.position.fret) for note in event] for event in assign_frets(groups, tuning, max_fret, capo)]


def test_acorde_de_do_abierto_sale_en_la_forma_de_libro():
    # C3 E3 G3 C4 E4 = x32010: la, re, sol, si, mi (cuerdas 1 a 5 contando desde E2 = 0)
    voicing = _fingered_positions([[parse_note(n) for n in ("C3", "E3", "G3", "C4", "E4")]])[0]
    assert sorted(voicing) == sorted([(1, 3), (2, 2), (3, 0), (4, 1), (5, 0)])


def test_escala_de_do_mayor_queda_en_la_primera_posicion():
    scale = [parse_note(n) for n in ("C4", "D4", "E4", "F4", "G4", "A4", "B4", "C5")]
    frets = [position for event in _fingered_positions([[midi] for midi in scale]) for _, position in event]
    assert max(frets) <= 8
    assert min(frets) >= 0


def test_pasaje_en_posicion_v_queda_en_los_trastes_5_a_9_de_la_cuerda_mi_aguda():
    passage = [parse_note(n) for n in ("A4", "B4", "C#5")]
    placed = [event[0] for event in _fingered_positions([[midi] for midi in passage])]
    assert all(string == 5 for string, _ in placed)
    assert all(5 <= fret <= 9 for _, fret in placed)


def test_la_sugerencia_no_repite_cuerda_dentro_de_un_acorde():
    chord = [parse_note(n) for n in ("E3", "G3", "B3")]
    result = assign_frets([chord], STANDARD, 19)[0]
    strings = [note.position.string for note in result]
    assert len(set(strings)) == len(strings)


def test_cada_nota_trae_alternativas_distintas_de_la_sugerida():
    result = assign_frets([[parse_note("G3")], [parse_note("B3")]], STANDARD, 19)
    for event in result:
        note = event[0]
        assert note.position not in note.alternatives
        assert len(note.alternatives) >= 1


def test_cejilla_hace_de_cuerda_al_aire():
    # Con cejilla en el traste 2, la nota de cejilla en la cuerda de mi grave es el traste 2 al aire.
    positions = candidate_positions(parse_note("F#2"), STANDARD, 19, capo=2)
    assert any(position.open and position.fret == 2 for position in positions)


def test_nota_fuera_del_mastil_lanza_error():
    with pytest.raises(ValueError, match="fuera del mástil"):
        assign_frets([[parse_note("C1")]], STANDARD, 19)


def test_sin_eventos_no_hay_asignacion():
    assert assign_frets([], STANDARD, 19) == ()
