"""The time window of the viewers whose notes pass a fixed playhead (rolls, tablature, strings, fingering, drums and
voice): where the playhead sits, which seconds are visible and how far ahead a falling roll looks."""
from __future__ import annotations

# The playhead sits at this fraction of the width (or of the falling height, from the bottom) in every viewer.
PLAYHEAD_FRACTION = 0.22


def window_bounds(now: float, window_seconds: float) -> tuple[float, float]:
    """The visible time interval, with the playhead fixed at PLAYHEAD_FRACTION of the width."""
    start = now - window_seconds * PLAYHEAD_FRACTION
    return start, start + window_seconds


def falling_lookahead(window_seconds: float) -> float:
    """The seconds a falling roll shows above its hit line: the part of the window that is still to come."""
    return window_seconds * (1.0 - PLAYHEAD_FRACTION)
