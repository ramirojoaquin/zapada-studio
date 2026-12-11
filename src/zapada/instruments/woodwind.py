"""Woodwinds (VIS-14 and the other woodwinds): written and sounding note, fingering per note and saxophone type
suggestion.

The fingering comes from the sheet's table (data/fingerings, see docs/instruments.md), in written pitch. The timbre
score stays as a hook: timbre_score receives the instrument id and returns 0 to 1.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from zapada.instruments.catalog import load_fingering_table
from zapada.instruments.fingering_tables import WoodwindFingering
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range

OCTAVE_SHIFT_PENALTY = 0.1  # per note that has to be shifted an octave to fit
TIMBRE_WEIGHT = 0.5  # weight of the timbre score when it is known (timbre part, later)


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

    The suggestion is by register and is editable in the app. With timbre_score (0 to 1 per id) the timbre is added.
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
