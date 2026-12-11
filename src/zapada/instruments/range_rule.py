"""Range rule (VIS-06): if a note does not fit the viewer's range, it is shown in the octave that fits and a notice is
given."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

OCTAVE_SEMITONES = 12


class RangeAdjustment(Enum):
    IN_RANGE = "in-range"
    OCTAVES_SHIFTED = "octaves-shifted"
    NO_FIT = "no-fit"


@dataclass(frozen=True)
class RangeFit:
    """midi: the note to show. octaves: octaves shifted (positive = up). With NO_FIT the note stays as it was."""

    midi: int
    adjustment: RangeAdjustment
    octaves: int


def fit_to_range(midi: int, low: int, high: int) -> RangeFit:
    """Shifts the note by octaves until it fits in [low, high]. If no octave fits, it returns NO_FIT."""
    if low > high:
        raise ValueError("the range is inverted: low is higher than high")
    if low <= midi <= high:
        return RangeFit(midi=midi, adjustment=RangeAdjustment.IN_RANGE, octaves=0)
    octaves = -(-(low - midi) // OCTAVE_SEMITONES) if midi < low else -((midi - high) // OCTAVE_SEMITONES)
    shifted = midi + octaves * OCTAVE_SEMITONES
    if not low <= shifted <= high:
        return RangeFit(midi=midi, adjustment=RangeAdjustment.NO_FIT, octaves=0)
    return RangeFit(midi=shifted, adjustment=RangeAdjustment.OCTAVES_SHIFTED, octaves=octaves)
