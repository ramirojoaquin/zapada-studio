"""Split of notes between the left and the right hand. Pure logic."""
from __future__ import annotations

ONSET_TOLERANCE = 0.05  # seconds: closer onsets form a chord
MAX_COMFORTABLE_SPAN = 14  # semitones a hand covers without effort
MIDDLE_C = 60
CONTINUITY_WEIGHT = 0.15
SPAN_WEIGHT = 3.0
CENTER_WEIGHT = 0.02
# Cost of a cut that puts a note with a known hand on the other side: far above any span or continuity cost, so it is
# only chosen when no cut of the chord respects the known hands (crossed hands, an R below an L).
CONTRADICTION_WEIGHT = 10_000.0


def group_by_onset(notes: list[dict]) -> list[list[int]]:
    """Note indices grouped by simultaneous onset (in the given order, which must be by start)."""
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
    # The left hand should not end up above the right one
    if left and right and max(left) > min(right):
        cost += SPAN_WEIGHT * (max(left) - min(right))
    # When a hand plays alone, it is pulled towards its natural register
    cost += CENTER_WEIGHT * (abs(left_mean - (MIDDLE_C - 12)) + abs(right_mean - (MIDDLE_C + 12)))
    return cost


def split_hands(notes: list[dict]) -> list[str]:
    """"L" or "R" per note. Keeps `hand` when given; otherwise picks the cut of each chord by dynamic programming.

    Each chord is split by pitch (low notes to L, high notes to R); the cut is chosen so the hands do not stretch, keep
    the continuity of their register and do not cross. A cut that contradicts known hands is only taken when every cut
    does (crossed hands); the known hands are restored at the end.
    """
    if all(note.get("hand") in ("L", "R") for note in notes):
        return [note["hand"] for note in notes]

    groups = group_by_onset(notes)
    states: list[dict[int, tuple[float, tuple[float, float], int | None]]] = []
    start_means = (MIDDLE_C - 12.0, MIDDLE_C + 12.0)
    for group in groups:
        ordered = sorted(group, key=lambda index: notes[index]["pitch"])
        known = {index: notes[index].get("hand") for index in ordered}
        layer: dict[int, tuple[float, tuple[float, float], int | None]] = {}
        for cut in range(len(ordered) + 1):
            left_indices, right_indices = ordered[:cut], ordered[cut:]
            contradictions = (sum(known[i] == "R" for i in left_indices)
                              + sum(known[i] == "L" for i in right_indices))
            left = [notes[i]["pitch"] for i in left_indices]
            right = [notes[i]["pitch"] for i in right_indices]
            best = None
            previous_options = states[-1].items() if states else [(None, (0.0, start_means, None))]
            for previous_cut, (previous_cost, previous_means, _) in previous_options:
                total = (previous_cost + _split_cost(left, right, previous_means)
                         + CONTRADICTION_WEIGHT * contradictions)
                if best is None or total < best[0]:
                    best = (total, previous_cut)
            means = (_mean(left, 0.0) if left else (states[-1][best[1]][1][0] if states else start_means[0]),
                     _mean(right, 0.0) if right else (states[-1][best[1]][1][1] if states else start_means[1]))
            layer[cut] = (best[0], means, best[1])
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
