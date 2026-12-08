"""Maderas (VIS-14 y las demás maderas): nota escrita y sonora, digitación por nota y sugerencia de tipo de saxo.

La digitación sale de la tabla de la ficha (data/fingerings, ver docs/instruments.md), en nota escrita. El puntaje de
timbre queda como enganche: timbre_score recibe el id del instrumento y devuelve 0 a 1.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable, Sequence

from zapada.instruments.catalog import load_fingering_table
from zapada.instruments.fingering_tables import WoodwindFingering
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range

OCTAVE_SHIFT_PENALTY = 0.1  # por nota que hay que correr una octava para que entre
TIMBRE_WEIGHT = 0.5  # peso del puntaje de timbre cuando se conoce (parte de timbre, más adelante)


def sounding_from_written(instrument: Instrument, written_midi: int) -> int:
    """Altura real (sonido) de una nota escrita en ese instrumento."""
    return written_midi + instrument.transposition


def written_from_sounding(instrument: Instrument, sounding_midi: int) -> int:
    """Nota escrita que hay que leer para sonar esa altura real."""
    return sounding_midi - instrument.transposition


def woodwind_fingerings(instrument: Instrument, sounding_midi: int) -> tuple[WoodwindFingering, ...]:
    """Digitaciones de la altura real en ese instrumento, la principal primero. Vacío sin tabla o fuera de la tabla."""
    if instrument.fingering_table is None:
        return ()
    table = load_fingering_table(instrument.fingering_table)
    return table.fingerings_for(written_from_sounding(instrument, sounding_midi))


@dataclass(frozen=True)
class SaxophoneSuggestion:
    """Tipo de saxo sugerido, con la fracción de notas que entran y las octavas corridas en total."""

    instrument_id: str
    fraction_in_range: float
    octaves_shifted: int
    score: float


def suggest_saxophones(
    sounding_midis: Sequence[int],
    saxophones: Sequence[Instrument],
    timbre_score: Callable[[str], float] | None = None,
) -> tuple[SaxophoneSuggestion, ...]:
    """Ordena los saxos por cuánto de la melodía entra en su rango real. Cada octava corrida resta un poco.

    La sugerencia es por registro y es editable en la app. Con timbre_score (0 a 1 por id) se suma el timbre.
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
        suggestions.append(SaxophoneSuggestion(instrument_id=saxophone.id, fraction_in_range=fraction, octaves_shifted=shifted, score=score))
    return tuple(sorted(suggestions, key=lambda suggestion: (-suggestion.score, suggestion.instrument_id)))
