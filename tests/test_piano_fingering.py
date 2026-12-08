"""Digitación del piano (COMP-10): escalas y arpegios de digitación conocida, acordes y manos."""
from __future__ import annotations

from itertools import pairwise

import numpy as np

from zapada.instruments.piano_fingering import HAND_LEFT, HAND_RIGHT, suggest_fingering


def finger_notes(pitches: list[int], hand: int, step: float = 0.5) -> list[int]:
    starts = np.arange(len(pitches)) * step
    hands = np.full(len(pitches), hand, dtype=np.int8)
    return suggest_fingering(starts, starts + step, np.array(pitches), hands).tolist()


def test_do_mayor_dos_octavas_mano_derecha() -> None:
    scale = [60, 62, 64, 65, 67, 69, 71, 72, 74, 76, 77, 79, 81, 83, 84]
    fingers = finger_notes(scale, HAND_RIGHT)
    assert fingers[:6] == [1, 2, 3, 1, 2, 3]  # el pulgar pasa por debajo del 3 en el Fa
    assert fingers[7] != 4 and all(1 <= finger <= 5 for finger in fingers)
    for previous, current, step in zip(fingers, fingers[1:], np.diff(scale), strict=False):
        assert previous != current or step == 0
        assert current > previous or current == 1  # sube de dedo o cruza con el pulgar


def test_do_mayor_una_octava_mano_derecha() -> None:
    assert finger_notes([60, 62, 64, 65, 67, 69, 71, 72], HAND_RIGHT) == [1, 2, 3, 1, 2, 3, 4, 5]


def test_do_mayor_una_octava_mano_izquierda() -> None:
    assert finger_notes([48, 50, 52, 53, 55, 57, 59, 60], HAND_LEFT) == [5, 4, 3, 2, 1, 3, 2, 1]


def test_la_escala_descendente_cruza_con_pulgar() -> None:
    fingers = finger_notes([72, 71, 69, 67, 65, 64, 62, 60], HAND_RIGHT)
    assert fingers == [5, 4, 3, 2, 1, 3, 2, 1]


def test_arpegio_do_mayor_mano_derecha() -> None:
    fingers = finger_notes([60, 64, 67, 72, 76], HAND_RIGHT)
    assert fingers[:3] == [1, 2, 3]
    assert all(previous != current for previous, current in pairwise(fingers))


def test_arpegio_do_mayor_mano_izquierda() -> None:
    fingers = finger_notes([36, 43, 48, 52, 55], HAND_LEFT)
    assert fingers[-1] == 1  # el pulgar queda arriba
    assert all(previous != current for previous, current in pairwise(fingers))


def test_una_nota_negra_evita_el_pulgar() -> None:
    fingers = finger_notes([61, 63, 66], HAND_RIGHT)
    assert fingers[0] != 1  # el pulgar no cae en la negra


def test_un_acorde_usa_dedos_distintos_en_orden() -> None:
    starts = np.zeros(3)
    fingers = suggest_fingering(starts, starts + 1.0, np.array([60, 64, 67]), np.full(3, HAND_RIGHT, dtype=np.int8))
    assert fingers.tolist() == [1, 3, 5]


def test_un_acorde_de_mano_izquierda_pone_el_pulgar_arriba() -> None:
    starts = np.zeros(3)
    fingers = suggest_fingering(starts, starts + 1.0, np.array([48, 52, 55]), np.full(3, HAND_LEFT, dtype=np.int8))
    assert fingers[2] == 1 and fingers.tolist() == sorted(fingers.tolist(), reverse=True)


def test_un_pasaje_de_acordes_digita_todas_las_notas() -> None:
    chords = [[60, 64, 67], [59, 62, 67], [60, 64, 67], [57, 60, 64]]
    starts = np.repeat(np.arange(len(chords)) * 1.0, 3)
    pitches = np.array([pitch for chord in chords for pitch in chord])
    fingers = suggest_fingering(starts, starts + 0.9, pitches, np.full(len(pitches), HAND_RIGHT, dtype=np.int8))
    for index in range(len(chords)):
        chord_fingers = fingers[index * 3:index * 3 + 3].tolist()
        assert chord_fingers == sorted(set(chord_fingers))
        assert all(1 <= finger <= 5 for finger in chord_fingers)


def test_las_notas_sin_mano_no_llevan_dedo_y_las_manos_son_independientes() -> None:
    starts = np.array([0.0, 0.0, 0.5, 0.5])
    hands = np.array([HAND_RIGHT, HAND_LEFT, 0, HAND_RIGHT], dtype=np.int8)
    fingers = suggest_fingering(starts, starts + 0.4, np.array([64, 48, 50, 65]), hands)
    assert fingers[2] == 0
    assert fingers[0] > 0 and fingers[1] > 0 and fingers[3] > 0


def test_un_acorde_de_mas_de_cinco_alturas_no_se_digita() -> None:
    starts = np.zeros(6)
    fingers = suggest_fingering(starts, starts + 1.0, np.arange(60, 66), np.full(6, HAND_RIGHT, dtype=np.int8))
    assert fingers.tolist() == [0] * 6


def test_sin_notas_devuelve_vacio() -> None:
    empty = np.array([])
    assert suggest_fingering(empty, empty, empty.astype(int), empty.astype(np.int8)).tolist() == []
