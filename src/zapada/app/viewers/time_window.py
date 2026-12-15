"""The time window of the viewers whose notes pass a fixed playhead (rolls, tablature, strings, fingering, drums and
voice): where the playhead sits, which seconds are visible, how far ahead a falling roll looks and the beats and
eighths between the measures (the drum ruler and the grid of the roll lanes)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# The playhead sits at this fraction of the width (or of the falling height, from the bottom) in every viewer.
PLAYHEAD_FRACTION = 0.22
BEATS_PER_MEASURE = 4


def window_bounds(now: float, window_seconds: float) -> tuple[float, float]:
    """The visible time interval, with the playhead fixed at PLAYHEAD_FRACTION of the width."""
    start = now - window_seconds * PLAYHEAD_FRACTION
    return start, start + window_seconds


def falling_lookahead(window_seconds: float) -> float:
    """The seconds a falling roll shows above its hit line: the part of the window that is still to come."""
    return window_seconds * (1.0 - PLAYHEAD_FRACTION)


@dataclass(frozen=True)
class CountMark:
    """A mark of the ruler: its time, its label ("1".."4" or the eighth) and whether it is the first beat of the
    measure."""

    time: float
    beat: int  # 1 to BEATS_PER_MEASURE; 0 is the eighth between beats
    is_downbeat: bool


def count_marks(measure_times: np.ndarray, start: float, end: float,
                beats_per_measure: int = BEATS_PER_MEASURE) -> list[CountMark]:
    """Beats and eighths between `start` and `end`: each measure is split into equal beats and each beat into 2
    eighths. After the last measure it goes on with the length of the last one; before the first there is no ruler."""
    times = np.asarray(measure_times, dtype=np.float64)
    if len(times) < 2:
        return []
    last_length = float(times[-1] - times[-2])
    if last_length <= 0:
        return []
    marks: list[CountMark] = []
    first = max(0, int(np.searchsorted(times, start, side="right")) - 1)
    measure = first
    while True:
        measure_start = float(times[measure]) if measure < len(times) else float(times[-1]) + (
            measure - len(times) + 1) * last_length
        if measure_start > end:
            break
        measure_end = float(times[measure + 1]) if measure + 1 < len(times) else measure_start + last_length
        eighth = (measure_end - measure_start) / (2 * beats_per_measure)
        for step in range(2 * beats_per_measure):
            time = measure_start + step * eighth
            if start <= time <= end:
                beat = step // 2 + 1 if step % 2 == 0 else 0
                marks.append(CountMark(time, beat, step == 0))
        measure += 1
    return marks
