"""Cuerdas con trastes (VIS-11): cuerda y traste por nota con Viterbi y costos de tocabilidad. Lógica pura.

Un evento (acorde o nota suelta) es un grupo de notas que suenan juntas. Cada estado es una asignación de cuerda y traste
a esas notas, sin cuerdas repetidas. Entre eventos el costo mide cuánto se mueve la mano. Las alternativas de cada nota
son las demás posiciones posibles, ordenadas por cuánto empeoran el camino.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

MAX_COMFORTABLE_STRETCH = 3  # trastes que la mano abarca dentro de un acorde sin esfuerzo
STRETCH_COST = 2.0  # por traste de estiramiento por encima de MAX_COMFORTABLE_STRETCH, dentro de un evento
FRET_COST = 0.15  # por traste, prefiere la posición baja
OPEN_STRING_COST = 0.2  # cuerda al aire o en la cejilla
POSITION_CHANGE_COST = 0.8  # por traste de cambio del centro de la mano entre eventos
FREE_POSITION_CHANGE = 2  # los cambios de hasta estos trastes no cuestan
BEAM_WIDTH = 64  # estados por evento que sobreviven (poda por costo propio del evento)
SUGGESTION_ALTERNATIVES = 3


@dataclass(frozen=True)
class StringPosition:
    """Cuerda (índice en la afinación, orden de la ficha) y traste absoluto. open = al aire o en la cejilla."""

    string: int
    fret: int
    open: bool


@dataclass(frozen=True)
class NoteFingering:
    """Posición sugerida para una nota y las demás posiciones posibles, de mejor a peor."""

    midi: int
    position: StringPosition
    alternatives: tuple[StringPosition, ...]


def candidate_positions(midi: int, tuning: tuple[int, ...], max_fret: int, capo: int = 0) -> tuple[StringPosition, ...]:
    """Todas las cuerdas y trastes que suenan esa nota. Con cejilla, la cejilla hace de cuerda al aire."""
    positions = []
    for string_index, open_midi in enumerate(tuning):
        relative = midi - (open_midi + capo)
        if relative < 0:
            continue
        if relative == 0:
            positions.append(StringPosition(string=string_index, fret=capo, open=True))
        elif capo + relative <= max_fret:
            positions.append(StringPosition(string=string_index, fret=capo + relative, open=False))
    return tuple(positions)


def _event_cost(positions: tuple[StringPosition, ...]) -> float:
    """Costo de tocar juntas esas posiciones: trastes, cuerdas al aire y estiramiento de la mano."""
    cost = 0.0
    fretted = []
    for position in positions:
        if position.open:
            cost += OPEN_STRING_COST
        else:
            cost += FRET_COST * position.fret
            fretted.append(position.fret)
    if len(fretted) > 1:
        span = max(fretted) - min(fretted)
        cost += STRETCH_COST * max(0, span - MAX_COMFORTABLE_STRETCH)
    return cost


def _hand_center(positions: tuple[StringPosition, ...]) -> float | None:
    """Centro de la mano en un evento: el traste medio de las notas pisadas. None si todo es al aire."""
    fretted = [position.fret for position in positions if not position.open]
    return sum(fretted) / len(fretted) if fretted else None


def _transition_cost(previous: tuple[StringPosition, ...], current: tuple[StringPosition, ...]) -> float:
    previous_center = _hand_center(previous)
    current_center = _hand_center(current)
    if previous_center is None or current_center is None:
        return 0.0
    move = abs(current_center - previous_center)
    return POSITION_CHANGE_COST * max(0.0, move - FREE_POSITION_CHANGE)


def _event_states(candidates: list[tuple[StringPosition, ...]]) -> list[tuple[StringPosition, ...]]:
    """Asignaciones válidas del evento (una cuerda por nota), con la poda del haz por costo propio."""
    states = []
    for combination in product(*candidates):
        strings = [position.string for position in combination]
        if len(set(strings)) == len(strings):
            states.append(combination)
    states.sort(key=_event_cost)
    return states[:BEAM_WIDTH]


def _alternatives_for_note(
    chosen: tuple[StringPosition, ...],
    note_index: int,
    candidates: tuple[StringPosition, ...],
    previous: tuple[StringPosition, ...] | None,
    following: tuple[StringPosition, ...] | None,
) -> tuple[StringPosition, ...]:
    """Otras posiciones de la misma nota, sin cuerdas repetidas, ordenadas por el costo local que suman."""
    used_strings = {position.string for index, position in enumerate(chosen) if index != note_index}

    def local_cost(event: tuple[StringPosition, ...]) -> float:
        cost = _event_cost(event)
        if previous is not None:
            cost += _transition_cost(previous, event)
        if following is not None:
            cost += _transition_cost(event, following)
        return cost

    options = []
    for position in candidates:
        if position == chosen[note_index] or position.string in used_strings:
            continue
        event = chosen[:note_index] + (position,) + chosen[note_index + 1 :]
        options.append((local_cost(event), position))
    options.sort(key=lambda option: option[0])
    return tuple(position for _, position in options[:SUGGESTION_ALTERNATIVES])


def assign_frets(
    groups: list[list[int]] | tuple[tuple[int, ...], ...],
    tuning: tuple[int, ...],
    max_fret: int,
    capo: int = 0,
) -> tuple[tuple[NoteFingering, ...], ...]:
    """Asigna cuerda y traste a cada nota de cada evento (lista de MIDI que suenan juntas) con el camino de menor costo.

    tuning: notas sonoras de las cuerdas, en el orden de la ficha. max_fret: último traste. capo: traste de la cejilla.
    Lanza ValueError si una nota no se puede tocar en ese instrumento.
    """
    if not groups:
        return ()
    event_candidates = []
    for group in groups:
        candidates = []
        for midi in group:
            options = candidate_positions(midi, tuning, max_fret, capo)
            if not options:
                raise ValueError(f"nota {midi} fuera del mástil de este instrumento")
            candidates.append(options)
        event_candidates.append(candidates)
    event_states = [_event_states(candidates) for candidates in event_candidates]

    costs = [[_event_cost(state) for state in event_states[0]]]
    pointers: list[list[int]] = [[-1] * len(event_states[0])]
    for event_index in range(1, len(event_states)):
        event_costs = []
        event_pointers = []
        for state in event_states[event_index]:
            best_total, best_previous = min(
                (
                    costs[event_index - 1][previous_index] + _transition_cost(previous_state, state),
                    previous_index,
                )
                for previous_index, previous_state in enumerate(event_states[event_index - 1])
            )
            event_costs.append(best_total + _event_cost(state))
            event_pointers.append(best_previous)
        costs.append(event_costs)
        pointers.append(event_pointers)

    chosen_indexes = [0] * len(event_states)
    chosen_indexes[-1] = min(range(len(costs[-1])), key=lambda index: costs[-1][index])
    for event_index in range(len(event_states) - 1, 0, -1):
        chosen_indexes[event_index - 1] = pointers[event_index][chosen_indexes[event_index]]
    chosen = [event_states[index][chosen_indexes[index]] for index in range(len(event_states))]

    result = []
    for event_index, group in enumerate(groups):
        previous = chosen[event_index - 1] if event_index > 0 else None
        following = chosen[event_index + 1] if event_index + 1 < len(chosen) else None
        notes = []
        for note_index, midi in enumerate(group):
            alternatives = _alternatives_for_note(
                chosen[event_index], note_index, tuple(event_candidates[event_index][note_index]), previous, following
            )
            notes.append(NoteFingering(midi=midi, position=chosen[event_index][note_index], alternatives=alternatives))
        result.append(tuple(notes))
    return tuple(result)
