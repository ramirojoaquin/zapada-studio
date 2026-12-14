# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright 2008-2010 Matthias Mauch and Queen Mary University of London (upstream: github.com/c4dm/nnls-chroma).
# Derived work: this module runs only in the chord analysis process, never inside the app.
"""Chordino: chords per frame from the NNLS chromagram, ported to NumPy.

Python port of Chordino (Vamp plugin) by Matthias Mauch, Centre for Digital Music, Queen Mary University of
London (https://github.com/c4dm/nnls-chroma, files Chordino.cpp, chromamethods.cpp and viterbi.cpp).
Copyright 2008-2010 Matthias Mauch and QMUL. This module derives from that code and, like it, is distributed under
the GNU General Public License, version 2 or later (GPL-2.0-or-later), compatible with the project's
GPL-3.0-or-later.

Changes from the original: the chord dictionary is the built-in one (the plugin's without `chord.dict`), with the
18 chord types on the 12 roots plus "no chord"; chord notes and names come out as a structure (root, type, bass)
and not as text, so the app reads them with its own harmony (`zapada.score.harmony`); the Viterbi is vectorized:
since the transition matrix is uniform off the diagonal, the best origin of each state comes from the largest and
the second largest of the previous frame.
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
# The chromagram's pitch classes count from A = 0; the app's count from C = 0.
A_PITCH_CLASS = 9

# (symbol suffix, allowed basses, chord notes), with the distances in semitones from the root. It is the order of
# Chordino's built-in dictionary; "" are the major chords and the ones with an inverted bass.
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
    """A dictionary state: root (C = 0), type suffix, notes (pitch classes, C = 0) and bass."""

    root: int
    suffix: str
    tones: frozenset[int]
    bass: int | None


@cache
def chord_states() -> tuple[ChordState, ...]:
    """The 216 chords in dictionary order (type, then root from A) and an empty state at the end."""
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
    """Matrix (217 x 24): 12 bass values (1 if it is the allowed bass, 0.5 if it is another chord note) and 12 treble
        values (1 on the chord notes), normalized by its root mean square; the empty state is favored with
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
    """Probability of each chord in each frame (frames x 217): product with the profile, clipped to 0..200 and
        normalized 1.3^value exponential."""
    stacked = np.concatenate([chroma.bass, chroma.treble], axis=1)
    values = stacked @ chord_profiles().T
    values[:, -1] *= NO_CHORD_WEIGHT
    values = np.clip(values, 0.0, MAX_CHORD_VALUE)
    salience = SALIENCE_BASE ** values
    return salience / salience.sum(axis=1, keepdims=True)


def viterbi_path(observations: np.ndarray) -> np.ndarray:
    """Most likely path starting at "no chord", with SELF_TRANSITION self-transition and the rest spread evenly. Each
        frame is normalized as in the original."""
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
    """An unread chord span: from, to (seconds) and its state."""

    start: float
    end: float
    state: ChordState


def estimate_chords(chroma: NnlsChroma, duration: float) -> list[RawChord]:
    """The chord spans of an NNLS chromagram; "no chord" spans are not returned."""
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
