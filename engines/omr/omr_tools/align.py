"""Alignment of the performance with the score (OMR) by DTW over onset events.

The events are grouped onsets (chords) with their pitch class profile (chroma). The DTW is a subsequence one: the
score is walked entirely, but the performance may have material before and after (intro, another piece at the end).
Memory O(score events x performance events) in bytes (only backtracking pointers); the cost is computed row by row.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

ONSET_GROUP_SECONDS = 0.05
HORIZONTAL_PENALTY = 0.1  # performance without a score event (ornaments, notes the OMR lost)
VERTICAL_PENALTY = 0.4  # score without a performed event; costlier than the horizontal one because, with a free end,
# leaving the last events unplayed competes with skipping the extra material at the end (see collapsed_measures)
SKIP_COST_CAP = 0.5  # an event on one side only costs at most this plus the penalty, not a whole mismatch
GOOD_MATCH_COST = 0.45  # maximum cost of a diagonal pair to use it as an anchor of the map
OUTLIER_NEIGHBOURS = 3  # anchors on each side to predict one by interpolation
OUTLIER_MIN_SECONDS = 0.25  # minimum tolerance; otherwise, one quarter note at the local tempo
COLLAPSE_RATIO = 0.25  # a measure faster than this fraction of the median tempo of the piece is collapsed
COLLAPSE_PASSES = 3  # releasing anchors may leave another collapsed measure next to it

STEP_DIAGONAL, STEP_VERTICAL, STEP_HORIZONTAL = 0, 1, 2


class AlignmentRejected(ValueError):
    """The performance cannot be aligned with this score (too little in common or unusable reference)."""


@dataclass(frozen=True)
class OnsetEvent:
    position: float  # seconds (performance) or quarter notes (score)
    pitches: tuple[int, ...]


@dataclass(frozen=True)
class Alignment:
    anchors_score: list[float]  # quarter notes of the score
    anchors_time: list[float]  # seconds of the performance, increasing
    path_cost: float  # mean cost per step of the path
    matched_events: int  # score events with a good anchor
    score_events: int
    performance_events: int
    released_measures: list[int]  # indices of collapsed measures whose anchors were released


def group_onsets(onsets: list[tuple[float, int]], window: float) -> list[OnsetEvent]:
    """Groups onsets (position, pitch) that fall within `window` of the first one of the group."""
    events: list[OnsetEvent] = []
    group: list[int] = []
    group_start = None
    for position, pitch in sorted(onsets):
        if group_start is not None and position - group_start >= window:
            events.append(OnsetEvent(group_start, tuple(sorted(set(group)))))
            group = []
            group_start = None
        if group_start is None:
            group_start = position
        group.append(pitch)
    if group_start is not None:
        events.append(OnsetEvent(group_start, tuple(sorted(set(group)))))
    return events


def chroma_features(events: list[OnsetEvent]) -> np.ndarray:
    """Chroma normalized per event (rows of norm 1)."""
    features = np.zeros((len(events), 12), dtype=np.float32)
    for row, event in enumerate(events):
        for pitch in event.pitches:
            features[row, pitch % 12] += 1.0
    norms = np.linalg.norm(features, axis=1, keepdims=True)
    if np.any(norms == 0):
        raise ValueError("An onset event has no pitches")
    return features / norms


def subsequence_dtw(score_features: np.ndarray, performance_features: np.ndarray,
                    horizontal_penalty: float = HORIZONTAL_PENALTY,
                    vertical_penalty: float = VERTICAL_PENALTY) -> tuple[list[tuple[int, int]], np.ndarray]:
    """Subsequence DTW: rows = score (walked entirely), columns = performance (free start and end).

    Returns the path [(row, column)] and the local cost of each pair of the path. Each row is solved vectorized: the
    horizontal step is accumulated with a cumulative sum and a cumulative minimum.
    """
    rows, columns = len(score_features), len(performance_features)
    if rows < 2 or columns < 2:
        raise AlignmentRejected("At least 2 events on each side are needed to align")
    steps = np.empty((rows, columns), dtype=np.uint8)
    previous = (1.0 - performance_features @ score_features[0]).astype(np.float64)
    steps[0, :] = STEP_DIAGONAL  # free start: the path may begin at any column
    for row in range(1, rows):
        local = 1.0 - performance_features @ score_features[row]
        from_diagonal = np.full(columns, np.inf, dtype=np.float64)
        from_diagonal[1:] = previous[:-1]
        skip = np.minimum(local, SKIP_COST_CAP)
        from_vertical = previous + vertical_penalty + skip
        from_diagonal = from_diagonal + local
        is_vertical = from_vertical < from_diagonal
        entry = np.where(is_vertical, from_vertical, from_diagonal)
        horizontal_cost = np.cumsum(skip + horizontal_penalty)
        best = horizontal_cost + np.minimum.accumulate(entry - horizontal_cost)
        is_horizontal = best < entry - 1e-9
        steps[row] = np.where(is_horizontal, STEP_HORIZONTAL, np.where(is_vertical, STEP_VERTICAL, STEP_DIAGONAL))
        previous = np.minimum(best, entry)
    column = int(np.argmin(previous))  # free end
    path = [(rows - 1, column)]
    row = rows - 1
    while row > 0:
        step = steps[row, column]
        if step == STEP_HORIZONTAL:
            column -= 1
        elif step == STEP_VERTICAL:
            row -= 1
        else:
            row -= 1
            column -= 1
        if column < 0:
            raise RuntimeError("The DTW left the matrix while backtracking")
        path.append((row, column))
    path.reverse()
    pair_costs = np.array([1.0 - float(performance_features[c] @ score_features[r]) for r, c in path])
    return path, pair_costs


def isotonic_increasing(values: np.ndarray) -> np.ndarray:
    """Isotonic (non-decreasing) regression by averaging neighbours that violate the order."""
    blocks: list[list[float]] = []  # [sum, count]
    for value in values:
        blocks.append([float(value), 1.0])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            total, count = blocks.pop()
            blocks[-1][0] += total
            blocks[-1][1] += count
    result = []
    for total, count in blocks:
        result.extend([total / count] * int(count))
    return np.array(result)


def outlier_mask(score_values: np.ndarray, times: np.ndarray) -> np.ndarray:
    """Marks anchors that stray more than one quarter note (at the local tempo) from the line between their
    neighbours."""
    count = len(times)
    mask = np.zeros(count, dtype=bool)
    span = OUTLIER_NEIGHBOURS
    for index in range(span, count - span):
        left, right = index - span, index + span
        score_step = score_values[right] - score_values[left]
        if score_step <= 0:
            continue
        rate = (times[right] - times[left]) / score_step
        predicted = times[left] + (score_values[index] - score_values[left]) * rate
        mask[index] = abs(times[index] - predicted) > max(OUTLIER_MIN_SECONDS, rate)
    return mask


def anchors_from_path(path: list[tuple[int, int]], pair_costs: np.ndarray, score_positions: list[float],
                      performance_times: list[float]) -> tuple[list[float], list[float]]:
    """Anchors (quarter note, second): per score event, the first onset it matches well."""
    first_time: dict[int, float] = {}
    for index, (row, column) in enumerate(path):
        if pair_costs[index] <= GOOD_MATCH_COST and row not in first_time:
            first_time[row] = performance_times[column]
    rows = sorted(first_time)
    if len(rows) < 2:
        raise AlignmentRejected("The alignment found too few matches with the score")
    score_values = np.array([score_positions[row] for row in rows])
    times = np.array([first_time[row] for row in rows])
    keep = ~outlier_mask(score_values, times)
    score_values, times = score_values[keep], isotonic_increasing(times[keep])
    unique_score, unique_times = [], []
    for score_value, time in zip(score_values, times, strict=True):
        if unique_score and time <= unique_times[-1]:
            continue  # the map has to be strictly increasing
        unique_score.append(float(score_value))
        unique_times.append(float(time))
    if len(unique_score) < 2:
        raise AlignmentRejected("The alignment left too few increasing anchors")
    return unique_score, unique_times


def collapsed_measures(boundaries: list[float], anchors_score: list[float], anchors_time: list[float]) -> list[int]:
    """Measures (indices) the map plays at less than COLLAPSE_RATIO of the median tempo of the piece.

    The free end of the DTW can pile the last measures into one instant (leaving score events unplayed is cheaper
    than skipping the extra material of the performance).
    """
    edges = np.asarray(boundaries, dtype=np.float64)
    seconds_per_quarter = np.diff(map_score_to_time(edges, anchors_score, anchors_time)) / np.diff(edges)
    reference = float(np.median(seconds_per_quarter))
    return [int(index) for index in np.flatnonzero(seconds_per_quarter < COLLAPSE_RATIO * reference)]


def release_collapsed_measures(boundaries: list[float], anchors_score: list[float],
                               anchors_time: list[float]) -> tuple[list[float], list[float], list[int]]:
    """Releases the anchors of the collapsed measures: they end up interpolated between the neighbouring anchors or,
    at the edges, extrapolated at the tempo of the nearby anchors."""
    score_values, times = list(anchors_score), list(anchors_time)
    released: set[int] = set()
    for _ in range(COLLAPSE_PASSES):
        collapsed = [index for index in collapsed_measures(boundaries, score_values, times) if index not in released]
        if not collapsed:
            break
        released.update(collapsed)
        ranges = [(boundaries[index], boundaries[index + 1]) for index in collapsed]
        kept = [(value, time) for value, time in zip(score_values, times, strict=True)
                if not any(start <= value < end for start, end in ranges)]
        if len(kept) < 2:
            raise AlignmentRejected("The alignment collapsed over almost the whole score")
        score_values, times = [value for value, _ in kept], [time for _, time in kept]
    return score_values, times, sorted(released)


def align_performance(score_events: list[OnsetEvent], performance_events: list[OnsetEvent],
                      measure_boundaries: list[float] | None = None) -> Alignment:
    """Aligns and returns the anchors of the map. With the measure starts (in quarter notes, plus the end of the last
    one) it also releases the collapsed measures."""
    path, pair_costs = subsequence_dtw(chroma_features(score_events), chroma_features(performance_events))
    anchors_score, anchors_time = anchors_from_path(
        path, pair_costs, [event.position for event in score_events], [event.position for event in performance_events]
    )
    released: list[int] = []
    if measure_boundaries is not None:
        anchors_score, anchors_time, released = release_collapsed_measures(measure_boundaries, anchors_score,
                                                                           anchors_time)
    return Alignment(anchors_score, anchors_time, float(np.mean(pair_costs)), len(anchors_score),
                     len(score_events), len(performance_events), released)


def map_score_to_time(positions: list[float] | np.ndarray, anchors_score: list[float],
                      anchors_time: list[float]) -> np.ndarray:
    """Quarter notes to seconds by linear interpolation between anchors; outside them, at the tempo of the edge."""
    positions = np.asarray(positions, dtype=np.float64)
    score_values = np.asarray(anchors_score)
    times = np.asarray(anchors_time)
    result = np.interp(positions, score_values, times)
    edge = min(len(score_values) - 1, 8)
    head_rate = (times[edge] - times[0]) / (score_values[edge] - score_values[0])
    tail_rate = (times[-1] - times[-1 - edge]) / (score_values[-1] - score_values[-1 - edge])
    before = positions < score_values[0]
    after = positions > score_values[-1]
    result[before] = times[0] - (score_values[0] - positions[before]) * head_rate
    result[after] = times[-1] + (positions[after] - score_values[-1]) * tail_rate
    return result
