"""Metales (VIS-15, VIS-20): pistones y vara por serie de armónicos. Lógica pura.

El tubo abierto suena sus armónicos. La ficha da el segundo armónico abierto (harmonic_base). Cada pistón o posición de
vara baja la altura en semitonos. Para una nota se buscan las combinaciones y el número de armónico que la dan dentro de
la tolerancia. El primer armónico (la nota de pedal) cuenta: en tubas y bombardinos el cuarto pistón lo baja a la
región grave. El corno doble tiene un gatillo (trigger_base): con el gatillo el mismo juego de pistones suena la serie
de la otra tonalidad. Los semitonos de los pistones (2, 1, 3 y 5) son la convención de la práctica; a revisar con un
músico.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations

VALVE_LOWERING_SEMITONES = (2, 1, 3, 5)  # pistones 1, 2, 3 y 4
SLIDE_POSITIONS = 7
MIN_PARTIAL = 1  # el primer armónico es la nota de pedal
MAX_PARTIAL = 16
TOLERANCE_SEMITONES = 0.5
THIRD_VALVE_ALONE = (3,)


@dataclass(frozen=True)
class BrassFingering:
    """Pistones presionados (1 a 4, vacío = al aire) o posición de vara, y el armónico que suena.

    trigger es True cuando el corno doble usa el gatillo (la serie de la otra tonalidad).
    """

    valves: tuple[int, ...]
    slide_position: int | None
    partial: int
    error_semitones: float
    trigger: bool = False


@dataclass(frozen=True)
class _Setting:
    """Un ajuste del instrumento: pistones o vara, su bajada, la base de su serie y si usa el gatillo."""

    valves: tuple[int, ...]
    slide_position: int | None
    lowering: int
    harmonic_base: int
    trigger: bool = False


def _partial_midi(harmonic_base: int, partial: int, lowering: int) -> float:
    """Altura (MIDI, con decimales) del armónico `partial` con esa bajada. El segundo armónico es la base."""
    return harmonic_base + 12 * math.log2(partial / 2) - lowering


def _fingerings_for_settings(midi: int, settings: list[_Setting]) -> tuple[BrassFingering, ...]:
    """Combina cada ajuste con cada armónico, y deja los que caen en la tolerancia."""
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
    """Combinaciones de pistones que dan la nota, la más sencilla primero (menos pistones, armónico más bajo).

    Con trigger_base (corno doble) se suman los ajustes con el gatillo, sobre la serie de esa tonalidad.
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
    """Menos pistones y armónico más bajo primero. El 3 solo suena bajo: la práctica toca 1-2 y deja el 3 de
    alterna, así que cuenta como 2 pistones y pierde el empate con 1-2."""
    is_third_alone = fingering.valves == THIRD_VALVE_ALONE
    return (len(fingering.valves) + int(is_third_alone), is_third_alone, fingering.partial,
            abs(fingering.error_semitones))


def slide_fingerings(sounding_midi: int, harmonic_base: int) -> tuple[BrassFingering, ...]:
    """Posiciones de la vara que dan la nota, la más cercana a la primera posición primero."""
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
