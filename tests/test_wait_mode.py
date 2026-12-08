"""Modo de espera: acordes, parada, comparación con notas de más, mano, transposición, loop y acompañamiento."""
import numpy as np

from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.app.work.wait_mode import (
    AccompanimentScheduler, HandChoice, PressKind, WaitTracker, build_chords,
)


def arreglos(notas):
    """(inicio, altura, mano) -> arreglos ordenados por inicio como los del índice de notas."""
    notas = sorted(notas)
    return (np.array([n[0] for n in notas]), np.array([n[0] + 0.5 for n in notas]),
            np.array([n[1] for n in notas], dtype=np.int16), np.full(len(notas), 90, dtype=np.int16),
            np.array([n[2] for n in notas], dtype=np.int8))


NOTAS = [(1.0, 60, HAND_RIGHT), (1.02, 64, HAND_RIGHT), (1.0, 48, HAND_LEFT), (2.0, 62, HAND_RIGHT),
         (2.5, 50, HAND_LEFT), (3.0, 65, HAND_RIGHT)]


def acordes(mano):
    inicios, _fines, alturas, _vel, manos = arreglos(NOTAS)
    return build_chords(inicios, alturas, manos, mano)


def test_agrupa_notas_cercanas_en_un_acorde():
    derecha = acordes(HandChoice.RIGHT)
    assert [(c.time, c.pitches) for c in derecha] == [(1.0, (60, 64)), (2.0, (62,)), (3.0, (65,))]
    assert derecha[0].hand == HAND_RIGHT


def test_filtra_por_mano():
    assert [c.pitches for c in acordes(HandChoice.LEFT)] == [(48,), (50,)]
    assert next(c.pitches for c in acordes(HandChoice.BOTH)) == (48, 60, 64)


def tracker(mano=HandChoice.RIGHT):
    rastreador = WaitTracker()
    rastreador.set_chords(acordes(mano))
    return rastreador


def test_para_en_el_acorde_y_espera_sin_importar_el_orden():
    rastreador = tracker()
    assert rastreador.advance_to(0.5) is None
    assert rastreador.advance_to(1.03).time == 1.0
    assert rastreador.next_stop_time() == 1.0
    assert rastreador.press(64).kind == PressKind.HIT
    resultado = rastreador.press(60)
    assert resultado.is_chord_done and not resultado.is_pass_done
    assert rastreador.waiting is None
    assert rastreador.advance_to(1.5) is None
    assert rastreador.advance_to(2.01).pitches == (62,)


def test_nota_de_mas_cuenta_como_error_y_no_avanza():
    rastreador = tracker()
    rastreador.advance_to(1.0)
    assert rastreador.press(61).kind == PressKind.WRONG
    assert rastreador.press(60).kind == PressKind.HIT
    assert rastreador.press(60).kind == PressKind.IDLE
    assert rastreador.waiting is not None
    assert rastreador.expected_pitches() == {64: HAND_RIGHT}
    assert rastreador.press(64).is_chord_done
    derecha = rastreador.stats.hand(HAND_RIGHT)
    assert (derecha.hits, derecha.wrong) == (2, 1)
    assert round(derecha.accuracy) == 67


def test_sin_espera_las_teclas_no_cuentan():
    rastreador = tracker()
    assert rastreador.press(60).kind == PressKind.IDLE
    assert rastreador.stats.is_empty()


def test_transposicion_la_altura_esperada_es_la_mostrada():
    rastreador = tracker()
    rastreador.set_transpose(2)
    rastreador.advance_to(2.0)
    assert rastreador.expected_pitches() == {64: HAND_RIGHT}
    assert rastreador.press(62).kind == PressKind.WRONG
    assert rastreador.press(64).is_chord_done


def test_vuelta_del_loop_reubica_el_cursor_y_cierra_la_pasada():
    rastreador = tracker()
    rastreador.set_bounds((1.9, 3.5))
    assert rastreador.advance_to(1.9) is None
    assert rastreador.advance_to(2.0).pitches == (62,)
    assert rastreador.press(62).is_chord_done
    assert rastreador.advance_to(3.0).pitches == (65,)
    final = rastreador.press(65)
    assert final.is_pass_done
    assert rastreador.last_pass.total().hits == 2
    assert rastreador.pass_stats.is_empty()
    assert rastreador.advance_to(3.4) is None
    assert rastreador.advance_to(1.95) is None
    assert rastreador.advance_to(2.0).pitches == (62,)


def test_salto_manual_cancela_la_espera():
    rastreador = tracker()
    rastreador.advance_to(1.0)
    assert rastreador.advance_to(2.6) is None
    assert rastreador.waiting is None
    assert rastreador.advance_to(3.0).pitches == (65,)


def test_reiniciar_estadisticas():
    rastreador = tracker()
    rastreador.advance_to(1.0)
    rastreador.press(61)
    rastreador.reset_stats()
    assert rastreador.stats.is_empty() and rastreador.last_pass is None


def planificador(mano=HandChoice.RIGHT):
    inicios, fines, alturas, vel, manos = arreglos(NOTAS)
    return AccompanimentScheduler(inicios, fines, alturas, vel, manos, mano)


def test_acompanamiento_manda_solo_la_mano_no_practicada_con_transposicion():
    plan = planificador()
    assert plan.advance(0.0, True, 3) == []
    plan.advance(0.8, True, 3)
    eventos = plan.advance(1.2, True, 3)
    assert [(e.is_on, e.pitch) for e in eventos] == [(True, 51)]
    eventos = plan.advance(1.6, True, 3)
    assert [(e.is_on, e.pitch) for e in eventos] == [(False, 51)]
    plan.advance(2.2, True, 3)
    assert [(e.is_on, e.pitch) for e in plan.advance(2.6, True, 3)] == [(True, 53)]


def test_acompanamiento_pausa_apaga_y_no_repite_notas():
    plan = planificador()
    plan.advance(0.5, True, 0)
    plan.advance(1.2, True, 0)
    assert [(e.is_on, e.pitch) for e in plan.advance(1.2, False, 0)] == [(False, 48)]
    assert plan.advance(1.3, True, 0) == []


def test_acompanamiento_espera_en_el_acorde_hasta_reanudar():
    inicios, fines, alturas, vel, manos = arreglos([(1.0, 60, HAND_RIGHT), (2.0, 48, HAND_LEFT)])
    plan = AccompanimentScheduler(inicios, fines, alturas, vel, manos, HandChoice.RIGHT)
    plan.advance(1.5, True, 0)
    assert plan.advance(2.05, True, 0, cap=2.0) == []
    plan.advance(2.0, False, 0)
    assert [(e.is_on, e.pitch) for e in plan.advance(2.01, True, 0)] == [(True, 48)]


def test_acompanamiento_vacio_con_ambas_manos():
    assert not planificador(HandChoice.BOTH).has_notes()
