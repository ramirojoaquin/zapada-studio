"""Cuerdas frotadas (VIS-19): posición de la mano y dedo para cada nota. Lógica pura.

Modelo por semitonos: en la 1.ª posición el 1.º, 2.º, 3.º y 4.º dedo caen a 2, 4, 5 y 7 semitonos de la cuerda al aire
(la escala de sol en la cuerda de sol, las cintas guía), y cada dedo también medio tono más abajo o más arriba
(`FINGER_REACH`), como el do natural en la cuerda de la. Cada posición sube la mano dos semitonos. Es una aproximación de tocabilidad;
a revisar con un músico.

La elección es un camino de menor costo sobre toda la melodía (programación dinámica, igual que las cuerdas con
trastes): cada nota tiene sus posiciones posibles, y el costo suma el uso de cada posición, el cambio de posición de la
mano y el cambio de cuerda. Una cuerda al aire no mueve la mano, así que no cuenta para el cambio de posición.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from zapada.instruments.viterbi import cheapest_path

FINGER_SEMITONES = {1: 2, 2: 4, 3: 5, 4: 7}
# Cada dedo también se apoya medio tono más abajo o más arriba de su cinta (el 2.º "bajo" del do en la cuerda de la,
# el 3.º "alto" del sol# en la de re): semitonos que alcanza cada dedo en la 1.ª posición.
FINGER_REACH = {1: (1, 2), 2: (3, 4), 3: (5, 6), 4: (7,)}
POSITIONS = (1, 2, 3, 4, 5, 6, 7)
POSITION_SHIFT_SEMITONES = 2
STRING_CHANGE_COST = 0.5
POSITION_CHANGE_COST = 1.0
POSITION_USE_COST = 0.1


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
            for finger, reach in FINGER_REACH.items():
                if offset - POSITION_SHIFT_SEMITONES * (position - 1) in reach:
                    options.append(BowedPosition(string=string_index, position=position, finger=finger))
    return tuple(options)


def highest_bowed_note(open_strings: Sequence[int]) -> int:
    """La nota más aguda que da el modelo: el dedo 4 en la última posición de la cuerda más aguda."""
    return max(open_strings) + FINGER_SEMITONES[4] + POSITION_SHIFT_SEMITONES * (POSITIONS[-1] - 1)


def _event_cost(option: BowedPosition) -> float:
    return 0.0 if option.open else POSITION_USE_COST * option.position


def _transition_cost(previous: BowedPosition, current: BowedPosition) -> float:
    cost = 0.0
    if not previous.open and not current.open:
        cost += POSITION_CHANGE_COST * abs(current.position - previous.position)
    if current.string != previous.string:
        cost += STRING_CHANGE_COST
    return cost


def assign_bowed(midis: Sequence[int], open_strings: Sequence[int],
                 fixed_position: int = 0) -> tuple[tuple[BowedPosition, ...], ...]:
    """Para cada nota, las posiciones posibles ordenadas: la primera es la elegida por el camino de menor costo.

    El resto son alternativas, ordenadas por lo que cuestan desde la nota anterior elegida. Con `fixed_position`
    (Posición del visor) solo se eligen esa posición y las cuerdas al aire, salvo en las notas que no entran ahí.
    Lanza ValueError si una nota no se puede tocar en esas cuerdas.
    """
    states = []
    for midi in midis:
        options = bowed_options(midi, open_strings)
        if fixed_position:
            options = tuple(option for option in options
                            if option.open or option.position == fixed_position) or options
        if not options:
            raise ValueError(f"la nota {midi} no se puede tocar en estas cuerdas al aire {tuple(open_strings)}")
        states.append(options)
    if not states:
        return ()
    chosen_indexes = cheapest_path(states, _event_cost, _transition_cost)
    result = []
    previous: BowedPosition | None = None
    for options, chosen_index in zip(states, chosen_indexes, strict=True):
        chosen = options[chosen_index]
        others = [option for index, option in enumerate(options) if index != chosen_index]
        others.sort(key=lambda option: _local_cost(option, previous))
        result.append((chosen, *others))
        previous = chosen
    return tuple(result)


def _local_cost(option: BowedPosition, previous: BowedPosition | None) -> float:
    cost = _event_cost(option)
    if previous is not None:
        cost += _transition_cost(previous, option)
    return cost
