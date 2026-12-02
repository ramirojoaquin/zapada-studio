"""Camino de menor costo sobre eventos (Viterbi). Lo usan las cuerdas con trastes y las cuerdas frotadas. Lógica pura."""
from __future__ import annotations

from typing import Callable, Sequence, TypeVar

State = TypeVar("State")


def cheapest_path(
    states: Sequence[Sequence[State]],
    event_cost: Callable[[State], float],
    transition_cost: Callable[[State, State], float],
) -> list[int]:
    """Índice del estado elegido en cada evento, con el camino de menor costo total.

    states[e] son los estados posibles del evento e (no vacío). event_cost mide cada estado; transition_cost, el paso
    entre el estado de un evento y el del siguiente.
    """
    if not states:
        return []
    costs = [[event_cost(state) for state in states[0]]]
    pointers: list[list[int]] = [[-1] * len(states[0])]
    for event_index in range(1, len(states)):
        event_costs = []
        event_pointers = []
        for state in states[event_index]:
            best_total, best_previous = min(
                (costs[event_index - 1][previous_index] + transition_cost(previous_state, state), previous_index)
                for previous_index, previous_state in enumerate(states[event_index - 1])
            )
            event_costs.append(best_total + event_cost(state))
            event_pointers.append(best_previous)
        costs.append(event_costs)
        pointers.append(event_pointers)
    chosen = [0] * len(states)
    chosen[-1] = min(range(len(costs[-1])), key=costs[-1].__getitem__)
    for event_index in range(len(states) - 1, 0, -1):
        chosen[event_index - 1] = pointers[event_index][chosen[event_index]]
    return chosen
