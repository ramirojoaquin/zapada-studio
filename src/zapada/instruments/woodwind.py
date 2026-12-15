"""Woodwinds (the other woodwinds): written and sounding note, fingering per note and saxophone type
suggestion.

The fingering comes from the sheet's table (data/fingerings, see docs/instruments.md), in written pitch. The saxophone
type is suggested by register and, when the track's audio is there, by timbre: the brightness of its notes
(zapada.audio.note_brightness) against the brightness a saxophone has at that point of its range.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from zapada.instruments.catalog import load_fingering_table
from zapada.instruments.fingering_tables import WoodwindFingering
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range

OCTAVE_SHIFT_PENALTY = 0.1  # per note that has to be shifted an octave to fit
TIMBRE_WEIGHT = 0.5  # weight of the timbre score when it is known
# Harmonic centroid a saxophone has at each point of its real range (0 the lowest note, 1 the highest), quadratic
# coefficients from the highest power, and the spread of the samples around it: measured on the 300 samples of the four
# saxophones of MTG SoloSax with scripts/measure-sax-brightness.py. Rich at the bottom (3.9), close to a sine at the top
# (1.8), the same curve on the four sizes.
BRIGHTNESS_CURVE = (3.32, -5.92, 4.40)
BRIGHTNESS_SPREAD = 0.94


def written_from_sounding(instrument: Instrument, sounding_midi: int) -> int:
    """Written note to read so it sounds at that real pitch."""
    return sounding_midi - instrument.transposition


def woodwind_fingerings(instrument: Instrument, sounding_midi: int) -> tuple[WoodwindFingering, ...]:
    """Fingerings of the real pitch on that instrument, the main one first. Empty without a table or outside the
    table."""
    if instrument.fingering_table is None:
        return ()
    table = load_fingering_table(instrument.fingering_table)
    return table.fingerings_for(written_from_sounding(instrument, sounding_midi))


def expected_brightness(instrument: Instrument, sounding_midi: int) -> float:
    """The harmonic centroid the saxophone has on that real pitch, from its position in the range."""
    position = (sounding_midi - instrument.range_low) / (instrument.range_high - instrument.range_low)
    return float(np.polyval(BRIGHTNESS_CURVE, position))


def timbre_scores(pitches: Sequence[int], centroids: Sequence[float],
                  saxophones: Sequence[Instrument]) -> dict[str, float]:
    """How much the measured brightness of the notes (pitch and harmonic centroid of each) sounds like each saxophone,
    0 to 1: the mean likelihood of each note against the curve of the saxophone, 0 for a note out of its range (that
    saxophone cannot have played it). Empty without measured notes."""
    if not len(pitches):
        return {}
    scores = {}
    for saxophone in saxophones:
        if not saxophone.is_pitched:
            continue
        total = 0.0
        for midi, centroid in zip(pitches, centroids, strict=True):
            if saxophone.range_low <= midi <= saxophone.range_high:
                distance = (centroid - expected_brightness(saxophone, int(midi))) / BRIGHTNESS_SPREAD
                total += math.exp(-0.5 * distance * distance)
        scores[saxophone.id] = total / len(pitches)
    return scores


@dataclass(frozen=True)
class SaxophoneSuggestion:
    """Suggested saxophone type, with the fraction of notes that fit and the octaves shifted in total."""

    instrument_id: str
    fraction_in_range: float
    octaves_shifted: int
    score: float


def suggest_saxophones(
    sounding_midis: Sequence[int],
    saxophones: Sequence[Instrument],
    timbre_score: Callable[[str], float] | None = None,
) -> tuple[SaxophoneSuggestion, ...]:
    """Sorts the saxophones by how much of the melody fits in their real range. Each shifted octave subtracts a little.

    The suggestion is by register and is editable in the app. With timbre_score (0 to 1 per id, see timbre_scores)
    the timbre is added with TIMBRE_WEIGHT.
    """
    if not sounding_midis:
        return ()
    suggestions = []
    for saxophone in saxophones:
        if not saxophone.is_pitched:
            continue
        inside = 0
        shifted = 0
        for midi in sounding_midis:
            fit = fit_to_range(midi, saxophone.range_low, saxophone.range_high)
            if fit.adjustment is RangeAdjustment.IN_RANGE:
                inside += 1
            elif fit.adjustment is RangeAdjustment.OCTAVES_SHIFTED:
                shifted += abs(fit.octaves)
        fraction = inside / len(sounding_midis)
        score = fraction - OCTAVE_SHIFT_PENALTY * shifted / len(sounding_midis)
        if timbre_score is not None:
            score += TIMBRE_WEIGHT * timbre_score(saxophone.id)
        suggestions.append(SaxophoneSuggestion(instrument_id=saxophone.id, fraction_in_range=fraction,
                                               octaves_shifted=shifted, score=score))
    return tuple(sorted(suggestions, key=lambda suggestion: (-suggestion.score, suggestion.instrument_id)))
