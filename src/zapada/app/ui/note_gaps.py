"""Repeated notes read as 2: where a note ends at (or after) the start of the next note on the same row, the viewers
draw it shorter so a gap of REPEAT_GAP_PIXELS separates them. Without it, 2 repeated notes of the same pitch (a new
bow stroke, a re-tongued note) look like one long note (docs/app.md, "Held notes cut in pieces")."""
from __future__ import annotations

import numpy as np

REPEAT_GAP_PIXELS = 2.0


def trim_repeated_notes(leads: np.ndarray, trails: np.ndarray, rows: np.ndarray,
                        min_length: float = 1.0) -> np.ndarray:
    """The trailing edges of the notes, pulled back so each one stops REPEAT_GAP_PIXELS before the leading edge of the
    next note that starts after it on the same row (`rows`: the pitch, or the lane), never shorter than `min_length`.
    `leads` and `trails` are pixels along the time axis, growing with time (in a falling view, minus the y)."""
    leads = np.asarray(leads, dtype=np.float64)
    trimmed = np.array(trails, dtype=np.float64)
    if len(leads) < 2:
        return trimmed
    rows = np.asarray(rows)
    order = np.lexsort((leads, rows))
    current, following = order[:-1], order[1:]
    limit = leads[following] - REPEAT_GAP_PIXELS
    touches = ((rows[current] == rows[following]) & (leads[following] > leads[current])
               & (trimmed[current] > limit))
    notes = current[touches]
    trimmed[notes] = np.maximum(leads[notes] + min_length, limit[touches])
    return trimmed
