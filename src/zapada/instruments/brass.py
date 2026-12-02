"""Metales (VIS-15, VIS-20): pistones y vara por serie de armónicos. Lógica pura.

El tubo abierto suena sus armónicos. La ficha da el segundo armónico abierto (harmonic_base). Cada pistón o posición de
vara baja la altura en semitonos. Para una nota se buscan las combinaciones y el número de armónico que la dan dentro de
la tolerancia. Los semitonos de los pistones (2, 1, 3 y 5) son la convención de la práctica; a revisar con un músico.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations

VALVE_LOWERING_SEMITONES = (2, 1, 3, 5)  # pistones 1, 2, 3 y 4
SLIDE_POSITIONS = 7
MAX_PARTIAL = 16
TOLERANCE_SEMITONES = 0.5


@dataclass(frozen=True)
class BrassFingering:
    """Pistones presionados (1 a 4, vacío = al aire) o posición de vara, y el armónico que suena."""

    valves: tuple[int, ...]
    slide_position: int | None
    partial: int
    error_semitones: float


def _partial_midi(harmonic_base: int, partial: int, lowering: int) -> float:
    """Altura (MIDI, con decimales) del armónico `partial` con esa bajada. El segundo armónico es la base."""
    return harmonic_base + 12 * math.log2(partial / 2) - lowering


def _fingerings_for_settings(
    midi: int,
    harmonic_base: int,
    settings: list[tuple[tuple[int, ...], int | None, int]],
) -> tuple[BrassFingering, ...]:
    """Combina cada ajuste (pistones o vara, con su bajada) con cada armónico, y deja los que caen en la tolerancia."""
    found = []
    for valves, slide_position, lowering in settings:
        for partial in range(2, MAX_PARTIAL + 1):
            error = midi - _partial_midi(harmonic_base, partial, lowering)
            if abs(error) <= TOLERANCE_SEMITONES:
                found.append(BrassFingering(valves=valves, slide_position=slide_position, partial=partial, error_semitones=error))
    return tuple(found)


def piston_fingerings(sounding_midi: int, harmonic_base: int, valves: int) -> tuple[BrassFingering, ...]:
    """Combinaciones de pistones que dan la nota, la más sencilla primero (menos pistones, armónico más bajo)."""
    settings = []
    for count in range(valves + 1):
        for combination in combinations(range(1, valves + 1), count):
            lowering = sum(VALVE_LOWERING_SEMITONES[valve - 1] for valve in combination)
            settings.append((combination, None, lowering))
    found = _fingerings_for_settings(sounding_midi, harmonic_base, settings)
    return tuple(sorted(found, key=lambda fingering: (len(fingering.valves), fingering.partial, abs(fingering.error_semitones))))


def slide_fingerings(sounding_midi: int, harmonic_base: int) -> tuple[BrassFingering, ...]:
    """Posiciones de la vara que dan la nota, la más cercana a la primera posición primero."""
    settings = [((), position, position - 1) for position in range(1, SLIDE_POSITIONS + 1)]
    found = _fingerings_for_settings(sounding_midi, harmonic_base, settings)
    return tuple(sorted(found, key=lambda fingering: (fingering.slide_position, fingering.partial, abs(fingering.error_semitones))))
