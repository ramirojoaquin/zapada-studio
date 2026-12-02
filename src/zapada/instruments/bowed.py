"""Cuerdas frotadas (VIS-19): posición de la mano y dedo para cada nota. Lógica pura.

Modelo por semitonos: en la 1.ª posición el 1.º, 2.º, 3.º y 4.º dedo caen a 2, 4, 5 y 7 semitonos de la cuerda al aire
(la escala de sol en la cuerda de sol). Cada posición sube la mano dos semitonos. Es una aproximación de tocabilidad;
a revisar con un músico. Se elige por nota, siguiendo la melodía: la posición se queda cerca de la anterior.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

FINGER_SEMITONES = {1: 2, 2: 4, 3: 5, 4: 7}
POSITIONS = (1, 2, 3, 4, 5, 6, 7)
POSITION_SHIFT_SEMITONES = 2
STRING_CHANGE_COST = 0.5
POSITION_CHANGE_COST = 1.0


@dataclass(frozen=True)
class BowedPosition:
    """Cuerda (índice en la ficha), posición (0 = al aire) y dedo (0 = al aire)."""

    string: int
    position: int
    finger: int

    @property
    def open(self) -> bool:
        return self.finger == 0


def bowed_options(midi: int, open_strings: Sequence[int]) -> tuple[BowedPosition, ...]:
    """Todas las combinaciones de cuerda, posición y dedo que dan la nota."""
    options = []
    for string_index, open_midi in enumerate(open_strings):
        offset = midi - open_midi
        if offset == 0:
            options.append(BowedPosition(string=string_index, position=0, finger=0))
            continue
        if offset < 0:
            continue
        for position in POSITIONS:
            for finger, semitones in FINGER_SEMITONES.items():
                if semitones + POSITION_SHIFT_SEMITONES * (position - 1) == offset:
                    options.append(BowedPosition(string=string_index, position=position, finger=finger))
    return tuple(options)


def _option_cost(option: BowedPosition, previous: BowedPosition | None) -> float:
    if option.open:
        cost = 0.0
    else:
        cost = 0.1 * option.position
    if previous is None:
        return cost
    previous_position = previous.position if not previous.open else 1
    cost += POSITION_CHANGE_COST * abs(option.position - previous_position)
    if option.string != previous.string:
        cost += STRING_CHANGE_COST
    return cost


def assign_bowed(midis: Sequence[int], open_strings: Sequence[int]) -> tuple[tuple[BowedPosition, ...], ...]:
    """Para cada nota, las posiciones posibles ordenadas: la primera es la sugerida, el resto son alternativas.

    Lanza ValueError si una nota no se puede tocar en esas cuerdas.
    """
    result = []
    previous: BowedPosition | None = None
    for midi in midis:
        options = bowed_options(midi, open_strings)
        if not options:
            raise ValueError(f"la nota {midi} no se puede tocar en estas cuerdas al aire {tuple(open_strings)}")
        ranked = tuple(sorted(options, key=lambda option: _option_cost(option, previous)))
        result.append(ranked)
        previous = ranked[0]
    return tuple(result)
