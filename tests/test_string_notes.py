"""Notas en los visores de cuerdas (F9a): cuerda, traste y dedo con la afinación, la cejilla y la zona elegidas;
posición y dedo en las frotadas; lo que suena, el acorde actual y el siguiente; el rasgueo sugerido."""
import numpy as np

from zapada.app.string_notes import (
    DOWN, REST, UP, build_bowed_notes, build_fretted_notes, build_strums, chord_at, interval_label, next_chord,
)
from zapada.app.tablature import instrument_neck
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note

CATALOG = load_catalog()
GUITAR = CATALOG.get("guitar")
# La menor y do mayor abiertos (1 s cada uno) y después 2 notas sueltas.
A_MINOR = [45, 52, 57, 60, 64]
C_MAJOR = [48, 52, 55, 60, 64]


def chords_and_melody():
    pitches = np.array(A_MINOR + C_MAJOR + [67, 69])
    starts = np.array([0.0] * 5 + [1.0] * 5 + [2.0, 2.5])
    return starts, starts + 0.9, pitches


def test_la_guitarra_pone_cada_nota_con_su_dedo():
    notes = build_fretted_notes(*chords_and_melody(), GUITAR, 0, instrument_neck(GUITAR))
    first = notes.event_notes(0)
    assert [(int(notes.strings[i]), int(notes.frets[i]), int(notes.fingers[i])) for i in first] == [
        (1, 0, 0), (2, 2, 2), (3, 2, 3), (4, 1, 1), (5, 0, 0)]
    assert notes.event_count == 4 and notes.dropped == 0
    # Cada nota suena lo que pide la parte.
    assert (np.asarray(GUITAR.strings)[notes.strings] + notes.frets == notes.pitches).all()


def test_lo_que_suena_el_acorde_y_el_que_sigue():
    notes = build_fretted_notes(*chords_and_melody(), GUITAR, 0, instrument_neck(GUITAR))
    assert list(notes.sounding(0.5)) == [0, 1, 2, 3, 4]
    assert notes.current_event(1.5) == 1 and list(notes.upcoming_events(1.5, 3)) == [2, 3]
    current = chord_at(notes, 0.5)
    assert current.symbol == "Am"
    assert next_chord(notes, 0.5, current)[1].symbol == "C"
    # En la melodía (una nota) sigue valiendo el último acorde.
    assert chord_at(notes, 2.6).symbol == "C"
    assert interval_label(60, current) == "3" and interval_label(57, current) == "R"


def test_la_transposicion_y_la_cejilla_mueven_el_mastil():
    starts, ends, pitches = chords_and_melody()
    shifted = build_fretted_notes(starts, ends, pitches, GUITAR, 2, instrument_neck(GUITAR))
    assert (shifted.pitches == pitches + 2).all()
    capo = build_fretted_notes(starts, ends, pitches + 2, GUITAR, 0, instrument_neck(GUITAR, capo=2))
    # Con cejilla en el 2 el la menor transpuesto sale con la misma forma, 2 trastes más arriba.
    assert [int(capo.frets[i]) for i in capo.event_notes(0)] == [2, 4, 4, 3, 2]
    assert [int(capo.fingers[i]) for i in capo.event_notes(0)] == [0, 2, 3, 1, 0]


def test_drop_d_baja_la_sexta():
    drop_d = next(tuning for tuning in GUITAR.tunings if tuning.name == "Drop D")
    notes = build_fretted_notes(np.array([0.0]), np.array([1.0]), np.array([parse_note("D2")]), GUITAR, 0,
                                instrument_neck(GUITAR, tuning=drop_d.strings))
    assert (int(notes.strings[0]), int(notes.frets[0]), int(notes.fingers[0])) == (0, 0, 0)


def test_el_bajo_sin_trastes_llega_hasta_su_rango():
    fretless = CATALOG.get("fretless-bass")
    notes = build_fretted_notes(np.array([0.0]), np.array([1.0]), np.array([parse_note("C3")]), fretless, 0,
                                instrument_neck(fretless))
    assert len(notes) == 1 and int(notes.frets[0]) > 0


def test_el_violin_lee_la_melodia_con_posicion_y_dedo_y_corre_la_octava():
    violin = CATALOG.get("violin")
    # La4 al aire, si4 y do#5 en la cuerda de la; el sol2 no entra en el violín y sube una octava.
    pitches = np.array([parse_note(name) for name in ("A4", "B4", "C#5", "G2")])
    starts = np.arange(4.0)
    notes = build_bowed_notes(starts, starts + 0.9, pitches, violin, 0)
    assert notes.strings.tolist()[:3] == [2, 2, 2]
    assert notes.fingers.tolist()[:3] == [0, 1, 2] and notes.hand_positions.tolist()[:3] == [0, 1, 1]
    assert int(notes.pitches[3]) == parse_note("G3") and notes.octave_shift() == 1
    fixed = build_bowed_notes(starts[:3], starts[:3] + 0.9, pitches[:3], violin, 0, fixed_position=3)
    assert set(fixed.hand_positions.tolist()) <= {0, 3}


def test_un_acorde_en_el_violin_toca_la_nota_mas_aguda():
    violin = CATALOG.get("violin")
    notes = build_bowed_notes(np.zeros(3), np.ones(3), np.array([62, 66, 69]), violin, 0)
    assert len(notes) == 1 and int(notes.pitches[0]) == 69 and notes.dropped == 2


def test_el_rasgueo_baja_en_las_corcheas_pares_y_sube_en_las_impares():
    ukulele = CATALOG.get("ukulele")
    chord = [60, 64, 67, 69]
    # Abajo, abajo-arriba, arriba-abajo-arriba a 0,25 s la corchea: el patrón folk.
    slots = [0, 2, 3, 5, 6, 7]
    starts = np.repeat([slot * 0.25 for slot in slots], 4)
    notes = build_fretted_notes(starts, starts + 0.2, np.tile(chord, len(slots)), ukulele, 0,
                                instrument_neck(ukulele))
    strums = build_strums(notes, "suggested")
    assert strums.is_down.tolist() == [True, True, False, False, True, False]
    assert strums.pattern == (DOWN, REST, DOWN, UP, REST, UP, DOWN, UP)
    assert build_strums(notes, "down").is_down.all()
    assert build_strums(notes, "alternate").is_down.tolist() == [True, False] * 3


def test_una_melodia_no_tiene_rasgueo():
    ukulele = CATALOG.get("ukulele")
    notes = build_fretted_notes(np.arange(4.0), np.arange(4.0) + 0.5, np.array([60, 62, 64, 65]), ukulele, 0,
                                instrument_neck(ukulele))
    assert len(build_strums(notes, "suggested")) == 0
