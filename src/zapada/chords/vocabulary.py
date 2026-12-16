"""The chords the hybrid reading can decode, as pitch-class sets over a root, and the templates that score them.

Two vocabularies, one per level of `analysis/chords.json` (docs/formats.md):

- General: triads, sevenths and the suspended fourth, in root position or with a chord tone in the bass (`C/E`,
  `Am7/G`), plus "no chord". It is what a region of the song is, and stays the same through passing colors.
- Expanded: a general chord with the extensions and alterations that sound at a given moment (9, 11, 13, b9, #9, #11,
  b13, the 6, a seventh over a triad, a suspension of its third), always over the same root and bass.

A chord is scored against a normalized pitch-class profile by a multinomial log-likelihood: each chord tone has a
share of the mass and the rest of the classes share a small floor, so a larger chord only wins when its extra tones
really carry weight (`treble_log_profiles`, `bass_log_profiles`).
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from functools import cache

import numpy as np

# Prior cost (log scale) of each general quality: the triads are free, the rest have to earn their place.
GENERAL_QUALITIES: tuple[tuple[str, frozenset[int], str], ...] = (
    ("maj", frozenset({0, 4, 7}), "triad"),
    ("min", frozenset({0, 3, 7}), "triad"),
    ("7", frozenset({0, 4, 7, 10}), "seventh"),
    ("maj7", frozenset({0, 4, 7, 11}), "seventh"),
    ("min7", frozenset({0, 3, 7, 10}), "seventh"),
    ("dim", frozenset({0, 3, 6}), "rare"),
    ("hdim7", frozenset({0, 3, 6, 10}), "rare"),
    ("dim7", frozenset({0, 3, 6, 9}), "rare"),
    ("aug", frozenset({0, 4, 8}), "rare"),
    ("sus4", frozenset({0, 5, 7}), "suspended"),
)
# The qualities that may take a chord tone other than the root in the bass (the rest only in root position).
INVERTIBLE_QUALITIES = frozenset({"maj", "min", "7", "maj7", "min7"})
NO_CHORD = "N"
# Extensions of the expanded level, in semitones above the root: which ones a general quality accepts as color.
NINTH, FLAT_NINTH, SHARP_NINTH = 2, 1, 3
ELEVENTH, SHARP_ELEVENTH = 5, 6
THIRTEENTH, FLAT_THIRTEENTH = 9, 8
MINOR_SEVENTH, MAJOR_SEVENTH = 10, 11
ALTERATIONS = frozenset({FLAT_NINTH, SHARP_NINTH, SHARP_ELEVENTH, FLAT_THIRTEENTH})
EXTENSIONS_BY_QUALITY: dict[str, frozenset[int]] = {
    "maj": frozenset({NINTH, ELEVENTH, SHARP_ELEVENTH, THIRTEENTH, MINOR_SEVENTH, MAJOR_SEVENTH}),
    "min": frozenset({NINTH, ELEVENTH, THIRTEENTH, MINOR_SEVENTH, FLAT_THIRTEENTH}),
    "7": frozenset({NINTH, FLAT_NINTH, SHARP_NINTH, ELEVENTH, SHARP_ELEVENTH, THIRTEENTH, FLAT_THIRTEENTH}),
    "maj7": frozenset({NINTH, SHARP_ELEVENTH, THIRTEENTH}),
    "min7": frozenset({NINTH, ELEVENTH, THIRTEENTH}),
    "dim": frozenset({MINOR_SEVENTH}),
    "hdim7": frozenset({NINTH, ELEVENTH}),
    "dim7": frozenset(),
    "aug": frozenset({MINOR_SEVENTH, NINTH}),
    "sus4": frozenset({NINTH, MINOR_SEVENTH, THIRTEENTH}),
}
# Suspensions of the expanded level: the third is replaced by the fourth or the second.
SUSPENSIONS = (ELEVENTH, NINTH)
MAX_ADDED_TONES = 2


@dataclass(frozen=True)
class Chord:
    """A chord: root and bass as pitch classes (C = 0), its quality and its tones in semitones above the root.
    `added` are the tones the expanded level adds to its general chord (empty in the general vocabulary) and
    `suspended` the tone that replaced the third. The empty chord has root -1."""

    root: int
    quality: str
    intervals: frozenset[int]
    bass: int
    added: frozenset[int] = frozenset()
    suspended: int | None = None

    @property
    def is_empty(self) -> bool:
        return self.root < 0

    @property
    def pitch_classes(self) -> frozenset[int]:
        return frozenset((self.root + interval) % 12 for interval in self.intervals)

    @property
    def family(self) -> tuple[int, str]:
        """Root and quality: chords of one family differ only in their bass."""
        return self.root, self.quality


EMPTY_CHORD = Chord(-1, NO_CHORD, frozenset(), -1)


@cache
def general_chords() -> tuple[Chord, ...]:
    """Every general chord (12 roots, each quality in root position and its inversions) and the empty one last."""
    chords: list[Chord] = []
    for root in range(12):
        for quality, intervals, _ in GENERAL_QUALITIES:
            basses = sorted(intervals) if quality in INVERTIBLE_QUALITIES else [0]
            chords.extend(Chord(root, quality, intervals, (root + bass) % 12) for bass in basses)
    chords.append(EMPTY_CHORD)
    return tuple(chords)


def quality_kind(quality: str) -> str:
    return next(kind for name, _, kind in GENERAL_QUALITIES if name == quality)


def expansions_of(chord: Chord) -> tuple[Chord, ...]:
    """The expanded chords a general chord admits: itself first, then up to MAX_ADDED_TONES of its extensions and the
    suspensions of its third (with or without its seventh), all over its root and bass."""
    if chord.is_empty:
        return (chord,)
    candidates = sorted(EXTENSIONS_BY_QUALITY[chord.quality] - chord.intervals)
    found = [chord]
    for count in range(1, MAX_ADDED_TONES + 1):
        for added in itertools.combinations(candidates, count):
            if MINOR_SEVENTH in added and MAJOR_SEVENTH in added:
                continue
            found.append(Chord(chord.root, chord.quality, chord.intervals | set(added), chord.bass, frozenset(added)))
    third = next((interval for interval in (3, 4) if interval in chord.intervals), None)
    bass_interval = (chord.bass - chord.root) % 12
    if third is not None and bass_interval != third and chord.quality in ("maj", "min", "7", "min7"):
        for suspension in SUSPENSIONS:
            if suspension not in chord.intervals:
                tones = (chord.intervals - {third}) | {suspension}
                found.append(Chord(chord.root, chord.quality, frozenset(tones), chord.bass, frozenset({suspension}),
                                   suspension))
    return tuple(found)


def treble_log_profiles(chords: tuple[Chord, ...], floor: float) -> np.ndarray:
    """Log-probabilities (chords x 12) of each pitch class under each chord: the chord tones share 1 - `floor`, the
    rest share `floor`. The empty chord is uniform."""
    profiles = np.empty((len(chords), 12))
    for index, chord in enumerate(chords):
        tones = chord.pitch_classes
        if not tones:
            profiles[index] = 1.0 / 12
            continue
        profiles[index] = floor / (12 - len(tones))
        profiles[index, sorted(tones)] = (1.0 - floor) / len(tones)
    return np.log(profiles)


# The least probability a chord tone keeps in a profile, so its logarithm stays finite.
MIN_SHARE = 1e-3


def bass_log_profiles(chords: tuple[Chord, ...], bass_share: float, floor: float) -> np.ndarray:
    """Log-probabilities (chords x 12) of the lowest pitch class: `bass_share` on the chord's bass, the other chord
    tones share what is left above `floor`, and the classes outside the chord share `floor`."""
    profiles = np.empty((len(chords), 12))
    for index, chord in enumerate(chords):
        tones = chord.pitch_classes
        if not tones:
            profiles[index] = 1.0 / 12
            continue
        others = sorted(tones - {chord.bass})
        profiles[index] = floor / (12 - len(tones))
        profiles[index, others] = max(1.0 - bass_share - floor, MIN_SHARE) / max(1, len(others))
        profiles[index, chord.bass] = bass_share
    return np.log(profiles)


def scale_fit(chords: tuple[Chord, ...], scale: frozenset[int]) -> np.ndarray:
    """1 for each chord whose tones all belong to `scale` (pitch classes), 0 otherwise; the empty chord gets 0."""
    return np.array([1.0 if chord.pitch_classes and chord.pitch_classes <= scale else 0.0 for chord in chords])
