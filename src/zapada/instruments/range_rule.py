"""Range rule (VIS-06): if a note does not fit the viewer's range, it is shown in the octave that fits and a notice is
given."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

OCTAVE_SEMITONES = 12


class RangeAdjustment(Enum):
    IN_RANGE = "en_rango"
    OCTAVES_SHIFTED = "octava_corrida"
    NO_FIT = "sin_octava_que_entre"


@dataclass(frozen=True)
class RangeFit:
    """midi: nota a mostrar. octaves: octavas corridas (positivo = arriba). Con NO_FIT la nota queda igual."""

    midi: int
    adjustment: RangeAdjustment
    octaves: int


def fit_to_range(midi: int, low: int, high: int) -> RangeFit:
    """Shifts the note by octaves until it fits in [low, high]. If no octave fits, it returns NO_FIT."""
    if low > high:
        raise ValueError("el rango es invertido: low mayor que high")
    if low <= midi <= high:
        return RangeFit(midi=midi, adjustment=RangeAdjustment.IN_RANGE, octaves=0)
    octaves = -(-(low - midi) // OCTAVE_SEMITONES) if midi < low else -((midi - high) // OCTAVE_SEMITONES)
    shifted = midi + octaves * OCTAVE_SEMITONES
    if not low <= shifted <= high:
        return RangeFit(midi=midi, adjustment=RangeAdjustment.NO_FIT, octaves=0)
    return RangeFit(midi=shifted, adjustment=RangeAdjustment.OCTAVES_SHIFTED, octaves=octaves)
