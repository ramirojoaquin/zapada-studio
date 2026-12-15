"""Which notes sound at an instant, for the fixed staff and the chord panel: the played ones and those already released
but still held by the sustain pedal.

No note is lost for being short: a note lasts on the staff at least its minimum figure, a sixteenth at the tempo of
the work (the same minimum figure as the score built from the transcription). So a staccato piano transcription (a
band piece: notes of 30 to 50 ms) looks the same as on the keyboard, which lights them all.
"""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence

import numpy as np

from zapada.app.viewers.note_index import HandNoteIndex
from zapada.works.work import PIANO_STEM_SOURCE

# Sources that come from transcribing audio: they carry almost inaudible notes the viewer drops if they sound with
# others.
TRANSCRIBED_SOURCES = frozenset({PIANO_STEM_SOURCE})
# A transcribed note with a known velocity below this one is almost inaudible: it is not shown while another sounds.
MIN_TRANSCRIBED_VELOCITY = 20
# The note stays lit an instant after its end, so a staccato does not flicker.
RELEASE_HOLD_SECONDS = 0.1
# Minimum figure of the staff: sixteenths per quarter, and its length without a tempo map (120 quarters per minute).
SIXTEENTHS_PER_BEAT = 4
DEFAULT_BEAT_SECONDS = 0.5
DEFAULT_MINIMUM_FIGURE_SECONDS = DEFAULT_BEAT_SECONDS / SIXTEENTHS_PER_BEAT


def minimum_figure_seconds(beats: Sequence[float]) -> float:
    """How long a sixteenth lasts at the tempo of the work: the median between beats of its tempo map; without at
    least 2 increasing beats, at 120 quarters per minute."""
    intervals = np.diff(np.asarray(beats, dtype=float))
    intervals = intervals[intervals > 0]
    if len(intervals) == 0:
        return DEFAULT_MINIMUM_FIGURE_SECONDS
    return float(np.median(intervals)) / SIXTEENTHS_PER_BEAT


def _shown_ends(index: HandNoteIndex, positions: np.ndarray, minimum_seconds: float) -> np.ndarray:
    """Until when each note is shown: its end, or its minimum figure if shorter."""
    return np.maximum(index.ends[positions], index.starts[positions] + minimum_seconds)


def _keep_audible(index: HandNoteIndex, positions: np.ndarray, is_transcribed: bool) -> np.ndarray:
    """Mask of the notes of `positions` that are shown: in a transcription, without the almost inaudible ones, unless
    they are the only ones (the staff is never empty while the keyboard lights notes)."""
    keep = np.ones(len(positions), dtype=bool)
    if is_transcribed:
        velocities = index.velocities[positions]
        audible = (velocities == 0) | (velocities >= MIN_TRANSCRIBED_VELOCITY)
        if audible.any():
            keep &= audible
    return keep


def find_sounding_notes(index: HandNoteIndex, seconds: float, is_transcribed: bool,
                        minimum_seconds: float = DEFAULT_MINIMUM_FIGURE_SECONDS) -> tuple[tuple[int, int], ...]:
    """Sorted, unique (pitch, hand) pairs of the notes sounding at `seconds` or that ended less than
    RELEASE_HOLD_SECONDS ago, each with at least `minimum_seconds` (the minimum figure). With `is_transcribed` the
    almost inaudible ones are dropped if they sound together with others."""
    positions = index.visible_positions(seconds - RELEASE_HOLD_SECONDS - minimum_seconds, seconds)
    positions = positions[_shown_ends(index, positions, minimum_seconds) > seconds - RELEASE_HOLD_SECONDS]
    if len(positions) == 0:
        return ()
    keep = _keep_audible(index, positions, is_transcribed)
    pairs = zip(index.pitches[positions][keep].tolist(), index.hands[positions][keep].tolist(), strict=True)
    return tuple(sorted(set(pairs)))


def sort_pedal_spans(spans: Sequence[dict] | None) -> tuple[tuple[float, float], ...]:
    """Pedal spans of notes.json ({"start", "end"}) as (start, end) pairs sorted by start."""
    return tuple(sorted((float(span["start"]), float(span["end"])) for span in spans or []))


def find_pedal_start(spans: Sequence[tuple[float, float]], seconds: float) -> float | None:
    """Since when the pedal is down at `seconds` (the last press), or None if it is up. `spans` sorted."""
    position = bisect_right(spans, (seconds, float("inf"))) - 1
    if position < 0:
        return None
    start, end = spans[position]
    return start if start <= seconds < end else None


def find_held_notes(index: HandNoteIndex, spans: Sequence[tuple[float, float]], seconds: float,
                    is_transcribed: bool,
                    minimum_seconds: float = DEFAULT_MINIMUM_FIGURE_SECONDS) -> tuple[tuple[int, int], ...]:
    """(pitch, hand) pairs only the pedal holds at `seconds`: they started after the last press of the pedal (still
    down) and already ended. It does not repeat the sounding pitches (`find_sounding_notes`); with the pedal up, or
    pressed again after they started, there are none."""
    pedal_start = find_pedal_start(spans, seconds)
    if pedal_start is None:
        return ()
    first = int(np.searchsorted(index.starts, pedal_start, side="left"))
    last = int(np.searchsorted(index.starts, seconds, side="right"))
    positions = np.arange(first, last)
    positions = positions[_shown_ends(index, positions, minimum_seconds) <= seconds - RELEASE_HOLD_SECONDS]
    if len(positions) == 0:
        return ()
    keep = _keep_audible(index, positions, is_transcribed)
    sounding = {pitch for pitch, _hand in find_sounding_notes(index, seconds, is_transcribed, minimum_seconds)}
    pairs = {(pitch, hand) for pitch, hand in zip(index.pitches[positions][keep].tolist(),
                                                  index.hands[positions][keep].tolist(), strict=True)
             if pitch not in sounding}
    by_pitch = {pitch: hand for pitch, hand in sorted(pairs)}
    return tuple(sorted(by_pitch.items()))
