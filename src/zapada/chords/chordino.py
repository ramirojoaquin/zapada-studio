"""Chordino: acordes por cuadro a partir del cromagrama NNLS, portado a NumPy.

Port a Python de Chordino (Vamp plugin) de Matthias Mauch, Centre for Digital Music, Queen Mary University of
London (https://github.com/c4dm/nnls-chroma, archivos Chordino.cpp, chromamethods.cpp y viterbi.cpp).
Copyright 2008-2010 Matthias Mauch y QMUL. Este módulo deriva de ese código y, como él, se distribuye bajo la
GNU General Public License, versión 2 o posterior (GPL-2.0-or-later), compatible con la GPL-3.0-or-later del
proyecto.

Cambios respecto del original: el diccionario de acordes es el incorporado (el del plugin sin `chord.dict`), con los
18 tipos de acorde en las 12 raíces más "sin acorde"; las notas del acorde y los nombres salen como estructura (raíz,
tipo, bajo) y no como texto, para que la app los lea con su propia armonía (`zapada.score.harmony`); el Viterbi se
vectoriza: como la matriz de transición es uniforme fuera de la diagonal, el mejor origen de cada estado sale del
mayor y el segundo mayor del cuadro anterior.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from functools import cache

import numpy as np

from zapada.chords.nnls_chroma import NnlsChroma

SELF_TRANSITION = 0.99
BOOST_NO_CHORD = 0.1
NO_CHORD_WEIGHT = 0.7
SALIENCE_BASE = 1.3
MAX_CHORD_VALUE = 200.0
# Las clases de altura del cromagrama cuentan desde A = 0; las de la app, desde C = 0.
A_PITCH_CLASS = 9

# (sufijo del símbolo, bajos permitidos, notas del acorde), con las distancias en semitonos desde la raíz. Es el
# orden del diccionario incorporado de Chordino; "" son los acordes mayores y los que llevan bajo invertido.
CHORD_TYPES: tuple[tuple[str, frozenset[int], frozenset[int]], ...] = (
    ("", frozenset({0}), frozenset({0, 4, 7})),
    ("", frozenset(), frozenset({0, 4, 7})),
    ("m", frozenset({0}), frozenset({0, 3, 7})),
    ("m", frozenset(), frozenset({0, 3, 7})),
    ("m7b5", frozenset({10}), frozenset({0, 3, 6, 10})),
    ("m7b5", frozenset({0}), frozenset({0, 3, 6, 10})),
    ("6", frozenset({0}), frozenset({0, 4, 7, 9})),
    ("7", frozenset({0}), frozenset({0, 4, 7, 10})),
    ("maj7", frozenset({0}), frozenset({0, 4, 7, 11})),
    ("m7", frozenset({0}), frozenset({0, 3, 7, 10})),
    ("m6", frozenset({0}), frozenset({0, 3, 7, 9})),
    ("", frozenset({4}), frozenset({0, 4, 7})),
    ("", frozenset({7}), frozenset({0, 4, 7})),
    ("dim", frozenset({0}), frozenset({0, 3, 6})),
    ("aug", frozenset({0}), frozenset({0, 4, 8})),
    ("", frozenset({2}), frozenset({0, 4, 7})),
    ("", frozenset({10}), frozenset({0, 4, 7})),
    ("7", frozenset({4}), frozenset({0, 4, 7, 10})),
)


@dataclass(frozen=True)
class ChordState:
    """Un estado del diccionario: raíz (C = 0), sufijo del tipo, notas (clases de altura, C = 0) y bajo."""

    root: int
    suffix: str
    tones: frozenset[int]
    bass: int | None


def no_chord_index() -> int:
    return len(CHORD_TYPES) * 12


@cache
def chord_states() -> tuple[ChordState, ...]:
    """Los 216 acordes en el orden del diccionario (tipo, luego raíz desde A) y un estado vacío al final."""
    states: list[ChordState] = []
    for suffix, basses, tones in CHORD_TYPES:
        for step in range(12):
            root = (A_PITCH_CLASS + step) % 12
            bass = (root + min(basses)) % 12 if basses and basses != {0} else None
            states.append(ChordState(root, suffix, frozenset((root + tone) % 12 for tone in tones), bass))
    states.append(ChordState(-1, "N", frozenset(), None))
    return tuple(states)


@cache
def chord_profiles() -> np.ndarray:
    """Matriz (217 x 24): 12 valores de graves (1 si es el bajo permitido, 0,5 si es otra nota del acorde) y 12 de
    agudos (1 en las notas del acorde), normalizada por su valor cuadrático medio; el estado vacío se favorece con
    BOOST_NO_CHORD."""
    profiles = np.zeros((len(CHORD_TYPES) * 12 + 1, 24))
    for type_index, (_, basses, tones) in enumerate(CHORD_TYPES):
        for step in range(12):
            for pitch_class in range(12):
                offset = (pitch_class - step) % 12
                if offset in basses:
                    profiles[type_index * 12 + step, pitch_class] = 1.0
                elif offset in tones:
                    profiles[type_index * 12 + step, pitch_class] = 0.5
                if offset in tones:
                    profiles[type_index * 12 + step, 12 + pitch_class] = 1.0
    profiles[-1, :12] = 0.5
    profiles[-1, 12:] = 1.0
    scale = np.sqrt((profiles ** 2).sum(axis=1) / 24)
    scale[-1] /= 1 + BOOST_NO_CHORD
    return profiles / scale[:, None]


def chord_salience(chroma: NnlsChroma) -> np.ndarray:
    """Probabilidad de cada acorde en cada cuadro (cuadros x 217): producto con el perfil, recorte a 0..200 y
    exponencial 1,3^valor normalizada."""
    stacked = np.concatenate([chroma.bass, chroma.treble], axis=1)
    values = stacked @ chord_profiles().T
    values[:, -1] *= NO_CHORD_WEIGHT
    values = np.clip(values, 0.0, MAX_CHORD_VALUE)
    salience = SALIENCE_BASE ** values
    return salience / salience.sum(axis=1, keepdims=True)


def viterbi_path(observations: np.ndarray) -> np.ndarray:
    """Camino más probable con arranque en "sin acorde", autotransición SELF_TRANSITION y el resto repartido
    parejo. Cada cuadro se normaliza como en el original."""
    frame_count, state_count = observations.shape
    other = (1 - SELF_TRANSITION) / (state_count - 1)
    delta = np.zeros(state_count)
    delta[-1] = observations[0, -1]
    delta /= delta.sum()
    origins = np.zeros((frame_count, state_count), dtype=np.int32)
    for frame in range(1, frame_count):
        order = np.argsort(delta)
        best, second = order[-1], order[-2]
        from_other = np.where(np.arange(state_count) == best, delta[second], delta[best]) * other
        from_other_index = np.where(np.arange(state_count) == best, second, best)
        from_self = delta * SELF_TRANSITION
        is_self = from_self >= from_other
        origins[frame] = np.where(is_self, np.arange(state_count), from_other_index)
        delta = np.where(is_self, from_self, from_other) * observations[frame]
        total = delta.sum()
        delta = delta / total if total > 0 else np.full(state_count, 1.0 / state_count)
    path = np.full(frame_count, state_count - 1, dtype=np.int32)
    path[-1] = int(np.argmax(delta))
    for frame in range(frame_count - 2, -1, -1):
        path[frame] = origins[frame + 1, path[frame + 1]]
    return path


@dataclass(frozen=True)
class RawChord:
    """Un tramo de acorde sin leer: desde, hasta (segundos) y su estado."""

    start: float
    end: float
    state: ChordState


def estimate_chords(chroma: NnlsChroma, duration: float) -> list[RawChord]:
    """Los tramos de acorde de un cromagrama NNLS; los tramos "sin acorde" no se devuelven."""
    if len(chroma.times) == 0:
        return []
    states = chord_states()
    path = viterbi_path(chord_salience(chroma))
    changes = np.concatenate([[0], np.nonzero(np.diff(path))[0] + 1])
    edges = np.concatenate([changes, [len(path)]])
    spans: list[RawChord] = []
    for first, last in itertools.pairwise(edges):
        state = states[int(path[first])]
        if state.root < 0:
            continue
        end = duration if last >= len(path) else float(chroma.times[last])
        spans.append(RawChord(0.0 if not spans and first <= 1 else float(chroma.times[first]), end, state))
    return spans
