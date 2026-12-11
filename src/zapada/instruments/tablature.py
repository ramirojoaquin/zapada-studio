"""Tablature without interface: string and fret of each note of a part on a fretted string instrument.

Each note goes to a string and a fret chosen with the F3 fingering algorithm (`instruments.fretted`, Viterbi with
playability costs). Before that, the range rule (VIS-06) shifts by octaves the note that does not fit the
instrument; how many were shifted is shown by the viewer's bar. A chord with more notes than strings keeps the
highest ones.

The piece is cut into independent stretches (at rests or every `MAX_SEGMENT_EVENTS` events) so the Viterbi,
quadratic in states per event, stays linear in the number of notes.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from zapada.instruments.fretted import assign_frets, candidate_positions, prefer_zone
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range

ONSET_TOLERANCE_SECONDS = 0.03
SEGMENT_GAP_SECONDS = 0.5
MAX_SEGMENT_EVENTS = 48
CROWDED_CHORD_NOTES = 3


@dataclass(frozen=True)
class TabNotes:
    """The notes already placed on the neck, sorted by start. `strings` is the string index in the sheet's tuning (0 the
    lowest); `octaves`, how many octaves each note was shifted to fit (VIS-06). `dropped` counts the notes that fit in
    no octave or that are left over in a chord."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    strings: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    frets: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    octaves: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    dropped: int = 0
    velocities: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))

    def __len__(self) -> int:
        return len(self.starts)

    @property
    def shifted_count(self) -> int:
        return int(np.count_nonzero(self.octaves))

    def octave_shift(self) -> int:
        return most_common_shift(self.octaves)


def most_common_shift(octaves: np.ndarray) -> int:
    """The most common shift among the shifted notes (positive is upward), 0 if none was shifted."""
    moved = octaves[octaves != 0]
    if not len(moved):
        return 0
    values, counts = np.unique(moved, return_counts=True)
    return int(values[np.argmax(counts)])


def group_events(starts: np.ndarray, pitches: np.ndarray) -> list[np.ndarray]:
    """Positions of the notes grouped by attack (those that start together within ONSET_TOLERANCE_SECONDS)."""
    events: list[list[int]] = []
    event_start = -np.inf
    for position in np.argsort(starts, kind="stable"):
        if starts[position] - event_start > ONSET_TOLERANCE_SECONDS:
            events.append([])
            event_start = starts[position]
        events[-1].append(int(position))
    return [np.array(sorted(event, key=lambda position: pitches[position])) for event in events]


def split_segments(events: list[np.ndarray], starts: np.ndarray, ends: np.ndarray) -> list[list[np.ndarray]]:
    segments: list[list[np.ndarray]] = []
    latest_end = -np.inf
    for event in events:
        onset = float(starts[event[0]])
        if not segments or onset - latest_end > SEGMENT_GAP_SECONDS or len(segments[-1]) >= MAX_SEGMENT_EVENTS:
            segments.append([])
        segments[-1].append(event)
        latest_end = max(latest_end, float(ends[event].max()))
    return segments


@dataclass(frozen=True)
class Neck:
    """The neck the tablature is built with: tuning, last fret, capo and preferred zone (Position)."""

    tuning: tuple[int, ...]
    frets: int
    capo: int = 0
    zone: tuple[int, int] | None = None


def _playable_event(pitches: list[int], neck: Neck) -> list[int]:
    """The event's notes that can be played together: without repeats and, if there are more than strings, the
    highest."""
    unique = sorted(set(pitches))
    unique = [pitch for pitch in unique if candidate_positions(pitch, neck.tuning, neck.frets, neck.capo)]
    return unique[-len(neck.tuning):]


def _assign_segment(groups: list[list[int]], neck: Neck):
    """Viterbi of the stretch, or None if some chord has no assignment without repeated strings."""
    try:
        return assign_frets(groups, neck.tuning, neck.frets, neck.capo, neck.zone)
    except ValueError:
        return None


def _greedy_positions(pitches: list[int], neck: Neck) -> list[tuple[int, int] | None]:
    """Fallback for tight chords: from the highest to the lowest, each note on its lowest fret of a string that stays
    free (None if none is left)."""
    used: set[int] = set()
    chosen: list[tuple[int, int] | None] = []
    for pitch in sorted(pitches, reverse=True):
        options = sorted(prefer_zone(candidate_positions(pitch, neck.tuning, neck.frets, neck.capo), neck.zone),
                         key=lambda position: position.fret)
        option = next((position for position in options if position.string not in used), None)
        if option is not None:
            used.add(option.string)
            chosen.append((option.string, option.fret))
        else:
            chosen.append(None)
    return chosen[::-1]


def instrument_neck(instrument: Instrument, tuning: tuple[int, ...] | None = None, capo: int = 0,
                    zone: tuple[int, int] | None = None) -> Neck:
    """The neck of a sheet. A fretless one (the fretless bass, `frets` 0) is played as far as its range reaches."""
    tuning = tuning or instrument.strings
    frets = instrument.frets or 0
    if not frets and tuning and instrument.range_high is not None:
        frets = max(0, instrument.range_high - max(tuning))
    return Neck(tuple(tuning), frets, min(capo, frets), zone)


def build_tab_notes(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, instrument: Instrument,
                    transpose: int = 0, neck: Neck | None = None,
                    velocities: np.ndarray | None = None) -> TabNotes:
    """Puts a part's notes on the instrument's neck (real pitch, plus the transposition that is seen). Without `neck`,
    the sheet's with its first tuning and no capo. `velocities` (0, unknown) travels with each note."""
    neck = neck or instrument_neck(instrument)
    tuning = neck.tuning
    if not tuning or not len(starts):
        return TabNotes(dropped=len(starts))
    # Below, the neck rules (the chosen tuning and the capo); above, the sheet's range.
    low = min(tuning) + neck.capo
    high = max(low, instrument.range_high)
    shown = np.asarray(pitches, dtype=np.int32) + transpose
    fitted = np.empty_like(shown)
    octaves = np.zeros(len(shown), dtype=np.int16)
    is_fitting = np.ones(len(shown), dtype=bool)
    for position, pitch in enumerate(shown):
        fit = fit_to_range(int(pitch), low, high)
        fitted[position] = fit.midi
        octaves[position] = fit.octaves
        is_fitting[position] = fit.adjustment != RangeAdjustment.NO_FIT
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    kept = np.flatnonzero(is_fitting)
    placed_positions: list[int] = []
    placed_strings: list[int] = []
    placed_frets: list[int] = []
    events = group_events(starts[kept], fitted[kept])
    for segment in split_segments([kept[event] for event in events], starts, ends):
        groups = [_playable_event([int(fitted[position]) for position in event], neck) for event in segment]
        if any(len(group) > CROWDED_CHORD_NOTES for group in groups):
            assigned = None
        else:
            assigned = _assign_segment(groups, neck) if all(groups) else None
        for event, group, event_index in zip(segment, groups, range(len(segment)), strict=False):
            if assigned is not None:
                positions = {note.midi: (note.position.string, note.position.fret) for note in assigned[event_index]}
            else:
                positions = {pitch: place for pitch, place in zip(group, _greedy_positions(group, neck), strict=False)
                             if place is not None}
            taken: set[int] = set()
            for position in event:
                pitch = int(fitted[position])
                if pitch in positions and pitch not in taken:
                    taken.add(pitch)
                    string, fret = positions[pitch]
                    placed_positions.append(int(position))
                    placed_strings.append(string)
                    placed_frets.append(fret)
    order = np.argsort(starts[placed_positions], kind="stable") if placed_positions else np.zeros(0, dtype=int)
    selected = np.asarray(placed_positions, dtype=int)[order]
    strengths = np.zeros(len(shown), dtype=np.int16) if velocities is None else np.asarray(velocities, dtype=np.int16)
    return TabNotes(starts[selected], ends[selected], np.asarray(placed_strings, dtype=np.int16)[order],
                    np.asarray(placed_frets, dtype=np.int16)[order], octaves[selected],
                    len(shown) - len(selected), strengths[selected])
