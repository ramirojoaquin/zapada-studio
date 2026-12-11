"""Lowest-cost path over events (Viterbi). Used by the fretted strings and the bowed strings. Pure logic."""
from __future__ import annotations

from collections.abc import Callable, Sequence


def cheapest_path[State](
    states: Sequence[Sequence[State]],
    event_cost: Callable[[State], float],
    transition_cost: Callable[[State, State], float],
) -> list[int]:
    """Index of the chosen state in each event, with the lowest total cost path.

    states[e] are the possible states of event e (not empty). event_cost measures each state; transition_cost, the step
    between one event's state and the next one's.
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
