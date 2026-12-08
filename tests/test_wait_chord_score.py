"""Puntaje por acorde del modo espera: la separación entre notas contra la tolerancia, los errores y la racha."""
from test_wait_mode import tracker

from zapada.app.viewers.note_index import HAND_RIGHT
from zapada.app.work.wait_mode import DEFAULT_TOLERANCE_SECONDS, MAX_TOLERANCE_SECONDS, MIN_TOLERANCE_SECONDS


def tocar_acorde(rastreador, at, separation):
    rastreador.advance_to(at)
    rastreador.press(60, 10.0)
    return rastreador.press(64, 10.0 + separation)


def test_acorde_dentro_de_la_tolerancia_suma_un_acorde_bueno():
    rastreador = tracker()
    assert tocar_acorde(rastreador, 1.0, 0.02).is_chord_ok
    derecha = rastreador.stats.hand(HAND_RIGHT)
    assert (derecha.chords_ok, derecha.chords_total) == (1, 1)
    assert derecha.chord_accuracy == 100.0


def test_acorde_con_notas_muy_separadas_cuenta_pero_no_es_bueno():
    rastreador = tracker()
    assert not tocar_acorde(rastreador, 1.0, 0.08).is_chord_ok
    derecha = rastreador.stats.hand(HAND_RIGHT)
    assert (derecha.chords_ok, derecha.chords_total) == (0, 1)


def test_la_tolerancia_mas_ancha_acepta_la_misma_separacion():
    rastreador = tracker()
    rastreador.set_tolerance(0.1)
    assert tocar_acorde(rastreador, 1.0, 0.08).is_chord_ok


def test_la_tolerancia_se_acota_y_arranca_en_el_valor_por_omision():
    rastreador = tracker()
    assert rastreador.tolerance_seconds == DEFAULT_TOLERANCE_SECONDS
    rastreador.set_tolerance(5.0)
    assert rastreador.tolerance_seconds == MAX_TOLERANCE_SECONDS
    rastreador.set_tolerance(0.0)
    assert rastreador.tolerance_seconds == MIN_TOLERANCE_SECONDS


def test_una_nota_de_mas_arruina_el_acorde():
    rastreador = tracker()
    rastreador.advance_to(1.0)
    rastreador.press(61, 10.0)
    rastreador.press(60, 10.0)
    assert not rastreador.press(64, 10.0).is_chord_ok


def test_racha_de_acordes_buenos_y_mejor_racha():
    rastreador = tracker()
    assert tocar_acorde(rastreador, 1.0, 0.0).is_chord_ok
    rastreador.advance_to(2.0)
    assert rastreador.press(62, 11.0).is_chord_ok
    assert rastreador.streak == 2
    rastreador.advance_to(3.0)
    rastreador.press(70, 12.0)
    assert not rastreador.press(65, 12.0).is_chord_ok
    assert (rastreador.streak, rastreador.best_streak) == (0, 2)
    rastreador.reset_stats()
    assert (rastreador.streak, rastreador.best_streak) == (0, 0)
