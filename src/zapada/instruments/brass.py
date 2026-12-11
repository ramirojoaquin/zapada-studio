"""Brass (VIS-15, VIS-20): valves and slide by harmonic series. Pure logic.

The open tube sounds its harmonics. The sheet gives the second open harmonic (harmonic_base). Each valve or slide
position lowers the pitch by semitones. For a note, the combinations and the harmonic number that give it within the
tolerance are searched. The first harmonic (the pedal note) counts: on tubas and euphoniums the fourth valve lowers
it into the low register. The double horn has a trigger (trigger_base): with the trigger the same set of valves
sounds the series of the other key. The valve semitones (2, 1, 3 and 5) are the practice convention; to be reviewed
with a musician.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations

VALVE_LOWERING_SEMITONES = (2, 1, 3, 5)  # valves 1, 2, 3 and 4
SLIDE_POSITIONS = 7
MIN_PARTIAL = 1  # the first harmonic is the pedal note
MAX_PARTIAL = 16
TOLERANCE_SEMITONES = 0.5
THIRD_VALVE_ALONE = (3,)


@dataclass(frozen=True)
class BrassFingering:
    """Valves pressed (1 to 4, empty = open) or slide position, and the harmonic that sounds.

    trigger is True when the double horn uses the trigger (the series of the other key).
    """

    valves: tuple[int, ...]
    slide_position: int | None
    partial: int
    error_semitones: float
    trigger: bool = False


@dataclass(frozen=True)
class _Setting:
    """An instrument setting: valves or slide, its lowering, the base of its series and whether it uses the trigger."""

    valves: tuple[int, ...]
    slide_position: int | None
    lowering: int
    harmonic_base: int
    trigger: bool = False


def _partial_midi(harmonic_base: int, partial: int, lowering: int) -> float:
    """Pitch (MIDI, with decimals) of the harmonic `partial` with that lowering. The second harmonic is the base."""
    return harmonic_base + 12 * math.log2(partial / 2) - lowering


def _fingerings_for_settings(midi: int, settings: list[_Setting]) -> tuple[BrassFingering, ...]:
    """Combines each setting with each harmonic, and keeps those that fall within the tolerance."""
    found = []
    for setting in settings:
        for partial in range(MIN_PARTIAL, MAX_PARTIAL + 1):
            error = midi - _partial_midi(setting.harmonic_base, partial, setting.lowering)
            if abs(error) <= TOLERANCE_SEMITONES:
                found.append(
                    BrassFingering(
                        valves=setting.valves,
                        slide_position=setting.slide_position,
                        partial=partial,
                        error_semitones=error,
                        trigger=setting.trigger,
                    )
                )
    return tuple(found)


def piston_fingerings(
    sounding_midi: int,
    harmonic_base: int,
    valves: int,
    trigger_base: int | None = None,
) -> tuple[BrassFingering, ...]:
    """Valve combinations that give the note, the simplest first (fewer valves, lower harmonic).

    With trigger_base (double horn) the settings with the trigger are added, over the series of that key.
    """
    settings = []
    for count in range(valves + 1):
        for combination in combinations(range(1, valves + 1), count):
            lowering = sum(VALVE_LOWERING_SEMITONES[valve - 1] for valve in combination)
            settings.append(_Setting(valves=combination, slide_position=None, lowering=lowering,
                                     harmonic_base=harmonic_base))
            if trigger_base is not None:
                settings.append(
                    _Setting(
                        valves=combination,
                        slide_position=None,
                        lowering=lowering,
                        harmonic_base=trigger_base,
                        trigger=True,
                    )
                )
    found = _fingerings_for_settings(sounding_midi, settings)
    return tuple(sorted(found, key=_piston_simplicity))


def _piston_simplicity(fingering: BrassFingering) -> tuple:
    """Fewer valves and lower harmonic first. The 3 only sounds low: in practice players use 1-2 and leave the 3 as an
    alternate, so it counts as 2 valves and loses the tie with 1-2."""
    is_third_alone = fingering.valves == THIRD_VALVE_ALONE
    return (len(fingering.valves) + int(is_third_alone), is_third_alone, fingering.partial,
            abs(fingering.error_semitones))


def slide_fingerings(sounding_midi: int, harmonic_base: int) -> tuple[BrassFingering, ...]:
    """Slide positions that give the note, the closest to first position first."""
    settings = [
        _Setting(valves=(), slide_position=position, lowering=position - 1, harmonic_base=harmonic_base)
        for position in range(1, SLIDE_POSITIONS + 1)
    ]
    found = _fingerings_for_settings(sounding_midi, settings)
    return tuple(
        sorted(
            found,
            key=lambda fingering: (fingering.slide_position, fingering.partial, abs(fingering.error_semitones)),
        )
    )
