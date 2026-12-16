"""The two levels of the hybrid chord reading, decoded from the evidence of `zapada.chords.evidence`.

- General level: one chord per harmonic region (`Am7`, `C/E`), by Viterbi over the beats with a change penalty that
  is lower on the downbeat and in the middle of the bar, and lower still when only the bass moves under the same
  chord. A passing color does not pay that penalty, so the region keeps its chord.
- Expanded level: inside each general chord, Viterbi over the half beats among that same chord with its extensions,
  alterations and suspensions (`expansions_of`) and, at a higher cost, a passing chord. Every expanded stretch lies
  inside one general chord and, unless it is marked as passing, keeps its root, its bass and its core tones. A color
  is a chord tone, not a passing note: it counts only where an accompaniment part sounds it (the melody and the lead
  voice never make one), for at least a beat, and a bar holds at most MAX_COLORS_PER_BAR colors or passing chords of
  the same general chord.

A chord's score in a cell is the sum, over the sources, of the source's weight times its confidence in that cell
times the log-likelihood of its pitch-class profile under the chord (`vocabulary`). A source with no confidence adds
nothing: without transcribed parts the reading is the audio's alone, and without audio, the notes' alone.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from zapada.chords.evidence import BeatGrid, CellEvidence
from zapada.chords.vocabulary import (
    ALTERATIONS,
    GENERAL_QUALITIES,
    Chord,
    bass_log_profiles,
    expansions_of,
    general_chords,
    quality_kind,
    scale_fit,
    treble_log_profiles,
)

# A tone sounds in a half beat for the expanded level when it has at least this share of the strongest pitch class of
# the accompaniment there (of the audio's, without accompaniment parts).
SUPPORT_SHARE = 0.25
# The shortest expanded color or passing chord, in half beats: one beat.
MIN_SPAN_CELLS = 2
# Colors or passing chords of one general chord in a bar (with no bars, in 4 beats).
MAX_COLORS_PER_BAR = 2
FALLBACK_BAR_CELLS = 8
MAJOR_SCALE = (0, 2, 4, 5, 7, 9, 11)
# The minor key admits its raised sixth and seventh too (melodic and harmonic minor: the V and the vii°).
MINOR_SCALE = (0, 2, 3, 5, 7, 8, 9, 10, 11)


@dataclass(frozen=True)
class DecodingParameters:
    """Weights of the sources and costs of the decoding, in log-likelihood units. The defaults were tuned on chord
    annotated data (docs/app.md, "Harmony and structure")."""

    audio_treble: float = 2.0
    audio_bass: float = 0.09
    notes_treble: float = 2.0
    notes_bass: float = 1.0
    treble_floor: float = 0.3
    bass_share: float = 0.6
    bass_floor: float = 0.15
    seventh_cost: float = 0.08
    rare_cost: float = 0.8
    suspended_cost: float = 2.7
    inversion_cost: float = 1.0
    no_chord_bonus: float = 0.11
    key_bonus: float = 0.3
    change_downbeat: float = 0.74
    change_half_bar: float = 3.5
    change_beat: float = 7.5
    bass_change_ratio: float = 0.6
    expanded_scale: float = 5.0
    extension_cost: float = 0.03
    alteration_cost: float = 1.6
    suspension_cost: float = 1.0
    passing_cost: float = 15.0
    expanded_change: float = 1.0


@dataclass(frozen=True)
class DecodedChord:
    """A decoded stretch: from cell `first` to cell `last` (excluded) of its grid. In the expanded level `general` is
    the index of the general chord it belongs to and `is_passing` says it is a passing chord."""

    first: int
    last: int
    chord: Chord
    general: int = -1
    is_passing: bool = False


def cell_scores(chords: tuple[Chord, ...], evidence: CellEvidence, parameters: DecodingParameters,
                scale: float = 1.0) -> np.ndarray:
    """Score (cells x chords) of each chord in each cell, without priors."""
    treble = treble_log_profiles(chords, parameters.treble_floor)
    bass = bass_log_profiles(chords, parameters.bass_share, parameters.bass_floor)
    scores = np.zeros((len(evidence.audio_treble.confidence), len(chords)))
    for weight, source, profiles in ((parameters.audio_treble, evidence.audio_treble, treble),
                                     (parameters.audio_bass, evidence.audio_bass, bass),
                                     (parameters.notes_treble, evidence.notes_treble, treble),
                                     (parameters.notes_bass, evidence.notes_bass, bass)):
        if weight > 0 and np.any(source.confidence > 0):
            scores += scale * weight * source.confidence[:, None] * (source.profiles @ profiles.T)
    return scores


def pitch_class_totals(evidence: CellEvidence, parameters: DecodingParameters) -> np.ndarray:
    """The weight of each pitch class over the whole song, from every treble source (for the key)."""
    total = (parameters.audio_treble * evidence.audio_treble.confidence[:, None] * evidence.audio_treble.profiles
             + parameters.notes_treble * evidence.notes_treble.confidence[:, None] * evidence.notes_treble.profiles)
    return total.sum(axis=0)


def key_scale(key: tuple[int, str] | None) -> frozenset[int]:
    if key is None:
        return frozenset()
    tonic, mode = key
    return frozenset((tonic + step) % 12 for step in (MINOR_SCALE if mode == "minor" else MAJOR_SCALE))


def general_priors(chords: tuple[Chord, ...], parameters: DecodingParameters, scale: frozenset[int]) -> np.ndarray:
    """Prior score of each general chord: the cost of its quality and of an inversion, the bonus of fitting the key
    and that of "no chord" (which wins where nothing sounds)."""
    costs = {"triad": 0.0, "seventh": parameters.seventh_cost, "rare": parameters.rare_cost,
             "suspended": parameters.suspended_cost}
    priors = np.array([parameters.no_chord_bonus if chord.is_empty
                       else -costs[quality_kind(chord.quality)] - (parameters.inversion_cost
                                                                   if chord.bass != chord.root else 0.0)
                       for chord in chords])
    if scale:
        priors += parameters.key_bonus * scale_fit(chords, scale)
    return priors


def change_costs(grid: BeatGrid, parameters: DecodingParameters) -> np.ndarray:
    """Cost of a chord change entering each cell: low on the downbeat, middle in the middle of the bar, high on the
    other beats. Without bars no beat is known to be strong, so every cell costs the middle one."""
    if not np.any(grid.is_downbeat):
        return np.full(len(grid), parameters.change_half_bar)
    bar_lengths = np.zeros(len(grid), dtype=int)
    start = 0
    for index in range(1, len(grid) + 1):
        if index == len(grid) or grid.is_downbeat[index]:
            bar_lengths[start:index] = index - start
            start = index
    costs = np.full(len(grid), parameters.change_beat)
    is_half_bar = (bar_lengths % 2 == 0) & (grid.positions * 2 == bar_lengths)
    costs[is_half_bar] = parameters.change_half_bar
    costs[grid.is_downbeat] = parameters.change_downbeat
    return costs


def viterbi(scores: np.ndarray, changes: np.ndarray, families: np.ndarray | None = None,
            family_ratio: float = 1.0) -> np.ndarray:
    """Best path (one state per cell) of `scores` (cells x states, already with priors), paying `changes[t]` to change
    state when entering cell t; between states of the same family (`families`, one id per state, contiguous) only
    `family_ratio` of it."""
    cell_count, state_count = scores.shape
    if cell_count == 0:
        return np.zeros(0, dtype=int)
    states = np.arange(state_count)
    if families is not None:
        family_starts = np.flatnonzero(np.r_[True, families[1:] != families[:-1]])
        family_of_state = np.cumsum(np.r_[True, families[1:] != families[:-1]]) - 1
    origins = np.zeros((cell_count, state_count), dtype=np.int64)
    delta = scores[0].copy()
    for cell in range(1, cell_count):
        best = int(np.argmax(delta))
        values = delta.copy()
        origin = states.copy()
        switch = delta[best] - changes[cell]
        is_switch = switch > values
        values[is_switch] = switch
        origin[is_switch] = best
        if families is not None:
            family_best = np.maximum.reduceat(delta, family_starts)
            family_argmax = np.array([start + int(np.argmax(delta[start:end])) for start, end in
                                      zip(family_starts, np.r_[family_starts[1:], state_count], strict=True)])
            within = family_best[family_of_state] - family_ratio * changes[cell]
            is_within = within > values
            values[is_within] = within[is_within]
            origin[is_within] = family_argmax[family_of_state][is_within]
        origins[cell] = origin
        delta = values + scores[cell]
    path = np.zeros(cell_count, dtype=int)
    path[-1] = int(np.argmax(delta))
    for cell in range(cell_count - 1, 0, -1):
        path[cell - 1] = origins[cell, path[cell]]
    return path


def runs(path: np.ndarray) -> list[tuple[int, int, int]]:
    """(first, last excluded, state) of each run of equal states."""
    if len(path) == 0:
        return []
    edges = np.flatnonzero(np.diff(path)) + 1
    starts = np.r_[0, edges]
    ends = np.r_[edges, len(path)]
    return [(int(first), int(last), int(path[first])) for first, last in zip(starts, ends, strict=True)]


def decode_general(evidence: CellEvidence, grid: BeatGrid, parameters: DecodingParameters,
                   key: tuple[int, str] | None) -> list[DecodedChord]:
    """The general level over the beats; "no chord" stretches are returned too (the caller drops them)."""
    chords = general_chords()
    scores = cell_scores(chords, evidence, parameters) + general_priors(chords, parameters, key_scale(key))[None, :]
    families = np.array([chord.root * 100 + index_of_quality(chord.quality) if not chord.is_empty else -1
                         for chord in chords])
    path = viterbi(scores, change_costs(grid, parameters), families, parameters.bass_change_ratio)
    return [DecodedChord(first, last, chords[state]) for first, last, state in runs(path)]


def index_of_quality(quality: str) -> int:
    return next(index for index, (name, _, _) in enumerate(GENERAL_QUALITIES) if name == quality)


def expansion_priors(expansions: Sequence[Chord], parameters: DecodingParameters) -> np.ndarray:
    """Prior of each expansion of a general chord: the chord itself is free; each added tone, each alteration and a
    suspension cost."""
    priors = []
    for chord in expansions:
        alterations = len(chord.added & ALTERATIONS)
        cost = parameters.extension_cost * (len(chord.added) - alterations) + parameters.alteration_cost * alterations
        if chord.suspended is not None:
            cost += parameters.suspension_cost - parameters.extension_cost
        priors.append(-cost)
    return np.array(priors)


def decode_expanded(general: Sequence[DecodedChord], evidence: CellEvidence, halves: BeatGrid,
                    parameters: DecodingParameters, key: tuple[int, str] | None) -> list[DecodedChord]:
    """The expanded level over the half beats (`evidence` and `halves` are the halves of the general grid, 2 per
    beat), region by region: a color only where its added tones sound (`sounding_tones`), none shorter than a beat
    and at most MAX_COLORS_PER_BAR colors or passing chords of the region in a bar."""
    scale = key_scale(key)
    every_chord = general_chords()
    every_score = cell_scores(every_chord, evidence, parameters, parameters.expanded_scale)
    every_prior = general_priors(every_chord, parameters, scale) - parameters.passing_cost
    sounding = sounding_tones(evidence)
    bars = bar_numbers(halves)
    expanded: list[DecodedChord] = []
    for index, region in enumerate(general):
        first, last = 2 * region.first, 2 * region.last
        if region.chord.is_empty:
            expanded.append(DecodedChord(first, last, region.chord, index))
            continue
        expansions = expansions_of(region.chord)
        is_passing = np.array([not chord.is_empty and chord.family != region.chord.family for chord in every_chord])
        passing = [chord for chord, flag in zip(every_chord, is_passing, strict=True) if flag]
        colors = cell_scores(expansions, slice_evidence(evidence, first, last), parameters, parameters.expanded_scale)
        colors += expansion_priors(expansions, parameters)[None, :]
        colors[~color_allowed(expansions, sounding[first:last])] = -np.inf
        scores = np.concatenate([colors, every_score[first:last, is_passing] + every_prior[is_passing][None, :]],
                                axis=1)
        path = viterbi(scores, np.full(last - first, parameters.expanded_change))
        path = limit_colors(drop_short_spans(path), bars[first:last])
        for start, end, state in runs(path):
            is_passing_state = state >= len(expansions)
            chord = passing[state - len(expansions)] if is_passing_state else expansions[state]
            expanded.append(DecodedChord(first + start, first + end, chord, index, is_passing_state))
    return expanded


def sounding_tones(evidence: CellEvidence) -> np.ndarray:
    """Which pitch classes sound in each cell (cells x 12) for a color: those the accompaniment parts play with at
    least SUPPORT_SHARE of their strongest class; without accompaniment, those of the audio."""
    accompaniment = evidence.accompaniment
    if accompaniment.any():
        strongest = accompaniment.max(axis=1, keepdims=True)
        return (accompaniment > 0) & (accompaniment >= SUPPORT_SHARE * strongest)
    audio = evidence.audio_treble
    strongest = audio.profiles.max(axis=1, keepdims=True)
    return (audio.confidence[:, None] > 0) & (audio.profiles > 0) & (audio.profiles >= SUPPORT_SHARE * strongest)


def color_allowed(expansions: Sequence[Chord], sounding: np.ndarray) -> np.ndarray:
    """(cells x expansions) whether each expansion may be chosen in each cell: the chord itself always; a color only
    where every tone it adds (or its suspension) sounds."""
    allowed = np.ones((len(sounding), len(expansions)), dtype=bool)
    for column, chord in enumerate(expansions):
        tones = chord.added | ({chord.suspended} if chord.suspended is not None else set())
        for tone in tones:
            allowed[:, column] &= sounding[:, (chord.root + tone) % 12]
    return allowed


def drop_short_spans(path: np.ndarray) -> np.ndarray:
    """The path with every color or passing chord shorter than MIN_SPAN_CELLS back to the region's chord (state 0)."""
    path = path.copy()
    for start, end, state in runs(path):
        if state != 0 and end - start < MIN_SPAN_CELLS:
            path[start:end] = 0
    return path


def bar_numbers(halves: BeatGrid) -> np.ndarray:
    """The bar of each half beat (counting from 0); without bars, groups of FALLBACK_BAR_CELLS."""
    if not np.any(halves.is_downbeat):
        return np.arange(len(halves)) // FALLBACK_BAR_CELLS
    return np.cumsum(halves.is_downbeat)


def limit_colors(path: np.ndarray, bars: np.ndarray) -> np.ndarray:
    """The path with at most MAX_COLORS_PER_BAR colors or passing chords (states other than 0, the region's chord) in
    any bar: while a bar has more, its shortest one goes back to the region's chord."""
    path = path.copy()
    while True:
        colors = [(end - start, start, end) for start, end, state in runs(path) if state != 0]
        crowded = next((bar for bar in np.unique(bars)
                        if sum(1 for _, start, end in colors if np.any(bars[start:end] == bar)) > MAX_COLORS_PER_BAR),
                       None)
        if crowded is None:
            return path
        _, start, end = min(color for color in colors if np.any(bars[color[1]:color[2]] == crowded))
        path[start:end] = 0


def slice_evidence(evidence: CellEvidence, first: int, last: int) -> CellEvidence:
    def cut(source):
        return type(source)(source.profiles[first:last], source.confidence[first:last])

    return CellEvidence(cut(evidence.audio_treble), cut(evidence.audio_bass), cut(evidence.notes_treble),
                        cut(evidence.notes_bass), evidence.accompaniment[first:last], evidence.reliabilities)
