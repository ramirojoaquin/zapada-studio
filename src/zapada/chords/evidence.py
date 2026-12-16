"""The evidence of the hybrid chord reading, per cell of the beat grid: what the harmonic mix sounds like (its NNLS
chroma), the pitch classes the accompaniment parts play and the lowest note of the bass part.

Cells are the beats of `analysis/beats.json` (the general level) or their halves (the expanded level). Each source
gives, per cell, a profile of the 12 pitch classes (C = 0) that sums 1 and a confidence from 0 to 1 (how much of it
there is): silence, a missing part or a part that does not play in that cell weigh nothing, so the fusion falls back
to what is left. No Qt, no files: the analysis process (`zapada.chords.analyze`) reads the work and passes arrays.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import numpy as np

# The NNLS chromagram counts from A = 0; the app counts from C = 0.
A_PITCH_CLASS = 9
# Without detected beats the grid is made of steps of this length (seconds).
FALLBACK_BEAT_SECONDS = 0.5
# A stretch before the first beat or after the last one shorter than this is joined to its neighbor.
MIN_EDGE_CELL_SECONDS = 0.2
# Audio confidence: a cell reaches 1 with this share of the loud cells' level (90th percentile).
AUDIO_FULL_SHARE = 0.25
LOUD_PERCENTILE = 90
# Notes confidence: a cell reaches 1 when its weighted notes add up to this many note-cells (a sustained triad is 3).
NOTES_FULL_AMOUNT = 1.5
# Bass confidence: a cell reaches 1 when the lowest note sounds for this share of it.
BASS_FULL_SHARE = 0.5
# A note quieter than this velocity (of 127) weighs half; louder, up to 1.
QUIET_VELOCITY = 40
# The notes of a bass part above its lowest note in a cell weigh less per octave above it.
BASS_OCTAVE_DECAY = 4.0


class Chromagram(Protocol):
    """A per-frame chromagram (NNLS Chroma's, which only the chords process computes): the time of the centre of each
    frame and 12 bass and 12 treble pitch classes with A = 0."""

    times: np.ndarray
    bass: np.ndarray
    treble: np.ndarray


class PartRole(StrEnum):
    """What a part does for the harmony: it plays the chords, the bass line or a melody over them."""

    ACCOMPANIMENT = "accompaniment"
    BASS = "bass"
    MELODY = "melody"


@dataclass(frozen=True)
class PartNotes:
    """The notes of a transcribed part: arrays of MIDI pitch, start and end (seconds) and velocity (1 to 127), its
    role and how much its transcription is trusted before looking at the audio (`prior`, 0 to 1)."""

    track: str
    role: PartRole
    pitches: np.ndarray
    starts: np.ndarray
    ends: np.ndarray
    velocities: np.ndarray
    prior: float = 1.0


@dataclass(frozen=True)
class BeatGrid:
    """Cells of the grid: start and end in seconds, whether each one starts a bar and its position in the bar
    (0 on the downbeat)."""

    starts: np.ndarray
    ends: np.ndarray
    is_downbeat: np.ndarray
    positions: np.ndarray

    def __len__(self) -> int:
        return len(self.starts)

    def halves(self) -> tuple[BeatGrid, np.ndarray]:
        """The grid split in halves (the expanded level's cells) and the beat each half belongs to."""
        middles = (self.starts + self.ends) / 2
        starts = np.ravel(np.column_stack([self.starts, middles]))
        ends = np.ravel(np.column_stack([middles, self.ends]))
        is_downbeat = np.ravel(np.column_stack([self.is_downbeat, np.zeros(len(self), dtype=bool)]))
        positions = np.ravel(np.column_stack([self.positions * 2, self.positions * 2 + 1]))
        return BeatGrid(starts, ends, is_downbeat, positions), np.repeat(np.arange(len(self)), 2)


def build_beat_grid(beats: Sequence[float], downbeats: Sequence[float], duration: float) -> BeatGrid:
    """Cells from beat to beat over the whole audio: the stretch before the first beat and after the last one are cut
    into cells of the typical beat length. Without beats (fewer than 2), steps of FALLBACK_BEAT_SECONDS and no bars."""
    times = np.array(sorted(beat for beat in beats if 0 <= beat < duration), dtype=float)
    if len(times) < 2:
        edges = np.append(np.arange(0.0, duration, FALLBACK_BEAT_SECONDS), duration)
        edges = _drop_short_last(edges)
        count = len(edges) - 1
        return BeatGrid(edges[:-1], edges[1:], np.zeros(count, dtype=bool), np.arange(count) % 4)
    step = float(np.median(np.diff(times)))
    before = np.arange(times[0] - step, MIN_EDGE_CELL_SECONDS - 1e-9, -step)[::-1]
    after = np.arange(times[-1] + step, duration - MIN_EDGE_CELL_SECONDS + 1e-9, step)
    edges = np.concatenate([[0.0] if times[0] > 1e-9 else [], before[before > MIN_EDGE_CELL_SECONDS], times,
                            after[after < duration], [duration]])
    edges = _drop_short_last(np.unique(edges))
    starts, ends = edges[:-1], edges[1:]
    downbeat_times = np.asarray(sorted(downbeats), dtype=float)
    is_downbeat = np.array([bool(len(downbeat_times)) and float(np.min(np.abs(downbeat_times - start))) < 0.05
                            for start in starts])
    positions = np.zeros(len(starts), dtype=int)
    position = 0
    for index in range(len(starts)):
        position = 0 if is_downbeat[index] else position + 1
        positions[index] = position
    return BeatGrid(starts, ends, is_downbeat, positions)


def _drop_short_last(edges: np.ndarray) -> np.ndarray:
    if len(edges) > 2 and edges[-1] - edges[-2] < MIN_EDGE_CELL_SECONDS:
        return np.delete(edges, -2)
    return edges


@dataclass(frozen=True)
class SourceEvidence:
    """One source over the cells: profiles (cells x 12, each row sums 1 or is all zero) and confidence (cells)."""

    profiles: np.ndarray
    confidence: np.ndarray

    @staticmethod
    def empty(count: int) -> SourceEvidence:
        return SourceEvidence(np.zeros((count, 12)), np.zeros(count))


def normalized_rows(weights: np.ndarray) -> np.ndarray:
    totals = weights.sum(axis=1, keepdims=True)
    return np.divide(weights, totals, out=np.zeros_like(weights), where=totals > 0)


def frame_weights(frame_times: np.ndarray, grid: BeatGrid) -> np.ndarray:
    """Matrix (cells x frames) with the share of each chroma frame in each cell: the frames whose instant falls in the
    cell, or the nearest frame when none does (a cell shorter than the hop)."""
    weights = np.zeros((len(grid), len(frame_times)))
    if len(frame_times) == 0:
        return weights
    first = np.searchsorted(frame_times, grid.starts, side="left")
    last = np.searchsorted(frame_times, grid.ends, side="left")
    for cell, (low, high) in enumerate(zip(first, last, strict=True)):
        if high > low:
            weights[cell, low:high] = 1.0 / (high - low)
        else:
            middle = (grid.starts[cell] + grid.ends[cell]) / 2
            weights[cell, int(np.argmin(np.abs(frame_times - middle)))] = 1.0
    return weights


def audio_evidence(chroma: Chromagram, grid: BeatGrid) -> tuple[SourceEvidence, SourceEvidence]:
    """Treble and bass evidence of the harmonic mix: the NNLS chroma averaged per cell, in C = 0 order. Its confidence
    is its level against the loud cells of the same song, so a quiet intro still counts and silence does not."""
    weights = frame_weights(chroma.times, grid)
    sources = []
    for frames in (chroma.treble, chroma.bass):
        cells = np.roll(np.clip(weights @ frames, 0.0, None), A_PITCH_CLASS, axis=1)
        level = cells.sum(axis=1)
        loud = float(np.percentile(level, LOUD_PERCENTILE)) if len(level) else 0.0
        confidence = np.clip(level / (AUDIO_FULL_SHARE * loud), 0.0, 1.0) if loud > 0 else np.zeros(len(level))
        sources.append(SourceEvidence(normalized_rows(cells), confidence))
    return sources[0], sources[1]


def velocity_weights(velocities: np.ndarray) -> np.ndarray:
    return np.clip(0.5 + 0.5 * (velocities - QUIET_VELOCITY) / (127 - QUIET_VELOCITY), 0.5, 1.0)


def overlaps(part: PartNotes, grid: BeatGrid) -> np.ndarray:
    """Matrix (cells x notes) of seconds each note sounds inside each cell."""
    if len(part.pitches) == 0:
        return np.zeros((len(grid), 0))
    return np.clip(np.minimum(grid.ends[:, None], part.ends[None, :])
                   - np.maximum(grid.starts[:, None], part.starts[None, :]), 0.0, None)


def pitch_class_weights(part: PartNotes, grid: BeatGrid) -> np.ndarray:
    """Weights (cells x 12) of a part's pitch classes: each note by the share of the cell it sounds and its velocity."""
    weights = np.zeros((len(grid), 12))
    if len(part.pitches) == 0:
        return weights
    shares = overlaps(part, grid) / (grid.ends - grid.starts)[:, None] * velocity_weights(part.velocities)[None, :]
    for pitch_class in range(12):
        weights[:, pitch_class] = shares[:, part.pitches % 12 == pitch_class].sum(axis=1)
    return weights


def lowest_note_weights(part: PartNotes, grid: BeatGrid) -> np.ndarray:
    """Weights (cells x 12) of the bass line: each note by the share of the cell it sounds, the lowest note of the cell
    in full and the ones above it less and less (BASS_OCTAVE_DECAY per octave), so a passing note of a walking line
    or a fill weighs less than the note the bar rests on."""
    weights = np.zeros((len(grid), 12))
    if len(part.pitches) == 0:
        return weights
    shares = overlaps(part, grid) / (grid.ends - grid.starts)[:, None]
    sounding = shares > 0
    lowest = np.where(sounding, part.pitches[None, :], 1000).min(axis=1)
    decay = np.where(sounding, BASS_OCTAVE_DECAY ** (-(part.pitches[None, :] - lowest[:, None]) / 12.0), 0.0)
    shares = shares * decay * velocity_weights(part.velocities)[None, :]
    for pitch_class in range(12):
        weights[:, pitch_class] = shares[:, part.pitches % 12 == pitch_class].sum(axis=1)
    return weights


def agreement(weights: np.ndarray, reference: SourceEvidence) -> float:
    """How well a part's pitch classes are heard in the harmonic mix where both sound (0 to 1): per cell, the share of
    the part's weight on each pitch class times how strong that class is in the mix against its strongest one, averaged
    over the cells. A part that plays what the mix sounds (a single bass note on the root, a full chord) is near 1;
    one made of wrong notes or harmonics is near 0; 0 when they never sound together."""
    profiles = normalized_rows(weights)
    is_shared = (weights.sum(axis=1) > 0) & (reference.confidence > 0)
    if not np.any(is_shared):
        return 0.0
    heard = reference.profiles[is_shared]
    strongest = heard.max(axis=1, keepdims=True)
    strength = np.divide(heard, strongest, out=np.zeros_like(heard), where=strongest > 0)
    return float(np.mean((profiles[is_shared] * strength).sum(axis=1)))


@dataclass(frozen=True)
class FusionWeights:
    """How the sources are fused. `melody` is the weight of a melody part next to an accompaniment part (passing
    melody notes should not move the chord); `agreement_floor` and `agreement_full` map a part's agreement with the
    mix to its reliability (below the floor it is not trusted at all, from `agreement_full` fully); `bass_in_treble`
    is the weight of the bass part among the chord tones."""

    melody: float = 0.1
    bass_in_treble: float = 0.2
    agreement_floor: float = 0.35
    agreement_full: float = 0.7
    accompaniment_as_bass: float = 0.79


@dataclass(frozen=True)
class CellEvidence:
    """Every source over a grid: audio treble and bass, notes (accompaniment and melody) and the bass part; the
    pitch classes the accompaniment parts alone sound (cells x 12, each part by its reliability; the expanded level
    takes a color only from them); and the reliability found for each part."""

    audio_treble: SourceEvidence
    audio_bass: SourceEvidence
    notes_treble: SourceEvidence
    notes_bass: SourceEvidence
    accompaniment: np.ndarray
    reliabilities: dict[str, float]


def part_reliability(part: PartNotes, weights: np.ndarray, audio: SourceEvidence | None,
                     fusion: FusionWeights) -> float:
    """The trust in a part: its prior times how well its notes match the mix (without audio, the prior alone)."""
    if audio is None or not np.any(audio.confidence > 0):
        return part.prior
    span = fusion.agreement_full - fusion.agreement_floor
    match = float(np.clip((agreement(weights, audio) - fusion.agreement_floor) / span, 0.0, 1.0))
    return part.prior * match


def notes_evidence(parts: Sequence[PartNotes], grid: BeatGrid, audio: SourceEvidence | None, fusion: FusionWeights,
                   known: dict[str, float] | None = None
                   ) -> tuple[SourceEvidence, SourceEvidence, np.ndarray, dict[str, float]]:
    """Treble evidence of the notes (accompaniment, melody weighed down, bass part a little), bass evidence (the
    bass part's lowest notes or, without a bass part, the accompaniment's lowest notes, weighed down) and the pitch
    class weights of the accompaniment alone, each part by its reliability (`known`, if it was already measured on
    another grid, or measured here against `audio`)."""
    count = len(grid)
    treble = np.zeros((count, 12))
    bass = np.zeros((count, 12))
    accompaniment = np.zeros((count, 12))
    accompaniment_bass = np.zeros((count, 12))
    reliabilities: dict[str, float] = {}
    for part in parts:
        weights = pitch_class_weights(part, grid)
        reliability = (known[part.track] if known is not None and part.track in known
                       else part_reliability(part, weights, audio, fusion))
        reliabilities[part.track] = reliability
        if reliability <= 0:
            continue
        if part.role == PartRole.BASS:
            bass += reliability * lowest_note_weights(part, grid)
            treble += fusion.bass_in_treble * reliability * weights
        elif part.role == PartRole.MELODY:
            treble += fusion.melody * reliability * weights
        else:
            treble += reliability * weights
            accompaniment += reliability * weights
            accompaniment_bass += reliability * lowest_note_weights(part, grid)
    if not bass.any():
        bass = fusion.accompaniment_as_bass * accompaniment_bass
    treble_evidence = SourceEvidence(normalized_rows(treble), np.clip(treble.sum(axis=1) / NOTES_FULL_AMOUNT, 0, 1))
    bass_evidence = SourceEvidence(normalized_rows(bass), np.clip(bass.sum(axis=1) / BASS_FULL_SHARE, 0, 1))
    return treble_evidence, bass_evidence, accompaniment, reliabilities


def gather_evidence(chroma: Chromagram | None, parts: Sequence[PartNotes], grid: BeatGrid, fusion: FusionWeights,
                    reliabilities: dict[str, float] | None = None) -> CellEvidence:
    """All the evidence over a grid; a missing source is empty (confidence 0). `reliabilities` reuses the trust in
    each part measured on another grid of the same song."""
    if chroma is None:
        audio_treble, audio_bass = SourceEvidence.empty(len(grid)), SourceEvidence.empty(len(grid))
    else:
        audio_treble, audio_bass = audio_evidence(chroma, grid)
    notes_treble, notes_bass, accompaniment, found = notes_evidence(
        parts, grid, None if chroma is None else audio_treble, fusion, reliabilities)
    return CellEvidence(audio_treble, audio_bass, notes_treble, notes_bass, accompaniment, found)
