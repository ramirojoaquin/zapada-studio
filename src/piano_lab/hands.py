"""Reparto de notas entre mano izquierda y derecha. Lógica pura."""
from __future__ import annotations


ONSET_TOLERANCE = 0.05  # segundos: ataques más cercanos forman un acorde
MAX_COMFORTABLE_SPAN = 14  # semitonos que abarca una mano sin esfuerzo
MIDDLE_C = 60
CONTINUITY_WEIGHT = 0.15
SPAN_WEIGHT = 3.0
CENTER_WEIGHT = 0.02


def group_by_onset(notes: list[dict]) -> list[list[int]]:
    """Índices de notas agrupados por ataque simultáneo (según el orden dado, que debe ser por inicio)."""
    groups: list[list[int]] = []
    group_start = None
    for index, note in enumerate(notes):
        if group_start is not None and note["start"] - group_start <= ONSET_TOLERANCE:
            groups[-1].append(index)
        else:
            groups.append([index])
            group_start = note["start"]
    return groups


def _span(pitches: list[int]) -> int:
    return max(pitches) - min(pitches) if pitches else 0


def _mean(pitches: list[int], fallback: float) -> float:
    return sum(pitches) / len(pitches) if pitches else fallback


def _split_cost(left: list[int], right: list[int], previous: tuple[float, float]) -> float:
    cost = SPAN_WEIGHT * (max(0, _span(left) - MAX_COMFORTABLE_SPAN) + max(0, _span(right) - MAX_COMFORTABLE_SPAN))
    left_mean, right_mean = _mean(left, previous[0]), _mean(right, previous[1])
    cost += CONTINUITY_WEIGHT * (abs(left_mean - previous[0]) + abs(right_mean - previous[1]))
    # La mano izquierda no debería quedar por encima de la derecha
    if left and right and max(left) > min(right):
        cost += SPAN_WEIGHT * (max(left) - min(right))
    # Cuando la mano aparece sola, tira hacia su registro natural
    cost += CENTER_WEIGHT * (abs(left_mean - (MIDDLE_C - 12)) + abs(right_mean - (MIDDLE_C + 12)))
    return cost


def split_hands(notes: list[dict]) -> list[str]:
    """Devuelve "L" o "R" por nota. Respeta `hand` si viene; si no, elige el corte de cada acorde por programación dinámica.

    Cada acorde se parte por altura en (graves → L, agudos → R); el corte se elige para no estirar
    las manos, mantener la continuidad del registro y no cruzarlas.
    """
    if all(note.get("hand") in ("L", "R") for note in notes):
        return [note["hand"] for note in notes]

    groups = group_by_onset(notes)
    states: list[dict[int, tuple[float, tuple[float, float], int | None]]] = []
    start_means = (MIDDLE_C - 12.0, MIDDLE_C + 12.0)
    for group_number, group in enumerate(groups):
        ordered = sorted(group, key=lambda index: notes[index]["pitch"])
        known = {index: notes[index].get("hand") for index in ordered}
        layer: dict[int, tuple[float, tuple[float, float], int | None]] = {}
        for cut in range(len(ordered) + 1):
            left_indices, right_indices = ordered[:cut], ordered[cut:]
            if any(known[i] == "R" for i in left_indices) or any(known[i] == "L" for i in right_indices):
                continue
            left = [notes[i]["pitch"] for i in left_indices]
            right = [notes[i]["pitch"] for i in right_indices]
            best = None
            previous_options = states[-1].items() if states else [(None, (0.0, start_means, None))]
            for previous_cut, (previous_cost, previous_means, _) in previous_options:
                total = previous_cost + _split_cost(left, right, previous_means)
                if best is None or total < best[0]:
                    best = (total, previous_cut)
            means = (_mean(left, 0.0) if left else (states[-1][best[1]][1][0] if states else start_means[0]),
                     _mean(right, 0.0) if right else (states[-1][best[1]][1][1] if states else start_means[1]))
            layer[cut] = (best[0], means, best[1])
        if not layer:
            layer[0] = (0.0, start_means, None)
        states.append(layer)

    cut = min(states[-1], key=lambda candidate: states[-1][candidate][0])
    assignment = ["R"] * len(notes)
    for group_number in range(len(groups) - 1, -1, -1):
        ordered = sorted(groups[group_number], key=lambda index: notes[index]["pitch"])
        for index in ordered[:cut]:
            assignment[index] = "L"
        cut = states[group_number][cut][2]
    for index, note in enumerate(notes):
        if note.get("hand") in ("L", "R"):
            assignment[index] = note["hand"]
    return assignment
