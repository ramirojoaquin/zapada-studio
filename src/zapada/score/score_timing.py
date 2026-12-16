"""From score time to audio time.

Verovio gives the score's time map (`renderToTimemap`): for each instant, which notes start and which end, measured
in quarter notes (`qstamp`). The work's audio does not follow that clock: a score built from the transcription
respects the performer's pulse (`<source>.tempo.json`) and an imported score sounds at the tempo of its MIDI. This
module converts quarter notes into audio seconds and answers which notes sound at an instant, without Qt.
"""
from __future__ import annotations

import json
import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import mido
import numpy as np

from zapada.errors import CodedError

REPEAT_SUFFIX = re.compile(r"-rend\d+$")
# microseconds per quarter note (120 per minute), the MIDI value without a tempo event
DEFAULT_MIDI_TEMPO = 500000


class ScoreTimingError(CodedError):
    """The tempo the score sounds at could not be read."""


@dataclass(frozen=True)
class TempoGrid:
    """Beats (audio seconds) and bars (start beat, beats of the bar) of a score's `.tempo.json`."""

    beats: tuple[float, ...]
    measures: tuple[tuple[int, int], ...]


def read_tempo_grid(path: Path) -> TempoGrid:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        beats = tuple(float(value) for value in document["beats"])
        measures = tuple((int(entry["start_beat"]), int(entry["beats"])) for entry in document["measures"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ScoreTimingError("tempo-map-unreadable", str(error), path=str(path)) from error
    return TempoGrid(beats, measures)


class QuarterClock:
    """Piecewise linear clock between (quarter note, second) points; outside the ends it follows the slope of the
    nearest stretch."""

    def __init__(self, quarters: Sequence[float], seconds: Sequence[float]) -> None:
        if len(quarters) != len(seconds) or len(quarters) < 2:
            raise ScoreTimingError("tempo-map-unreadable", "need at least two points", path="")
        self._quarters = np.asarray(quarters, dtype=float)
        self._seconds = np.asarray(seconds, dtype=float)

    @staticmethod
    def _interpolate(value: float, source: np.ndarray, target: np.ndarray) -> float:
        if value <= source[0]:
            slope = (target[1] - target[0]) / (source[1] - source[0]) if source[1] > source[0] else 0.0
            return float(target[0] + (value - source[0]) * slope)
        if value >= source[-1]:
            slope = (target[-1] - target[-2]) / (source[-1] - source[-2]) if source[-1] > source[-2] else 0.0
            return float(target[-1] + (value - source[-1]) * slope)
        return float(np.interp(value, source, target))

    def seconds_at(self, quarter: float) -> float:
        return self._interpolate(quarter, self._quarters, self._seconds)

    def quarter_at(self, seconds: float) -> float:
        return self._interpolate(seconds, self._seconds, self._quarters)


def grid_clock(measure_quarters: Sequence[float], end_quarter: float, grid: TempoGrid) -> QuarterClock:
    """Clock of a score built from the transcription: each bar occupies the beats the tempo map says.

    If Verovio counts other bars than the map (unfolded repeats, for example), there is no way to pair them one to one
    and each beat is taken as a quarter note."""
    if len(measure_quarters) != len(grid.measures):
        return QuarterClock(range(len(grid.beats)), grid.beats)
    quarters: list[float] = []
    seconds: list[float] = []
    bounds = [*measure_quarters, end_quarter]
    for index, (start_beat, beat_count) in enumerate(grid.measures):
        length = bounds[index + 1] - bounds[index]
        for step in range(beat_count):
            quarters.append(bounds[index] + length * step / beat_count)
            seconds.append(grid.beats[start_beat + step])
    last_start, last_count = grid.measures[-1]
    quarters.append(end_quarter)
    seconds.append(grid.beats[min(last_start + last_count, len(grid.beats) - 1)])
    return QuarterClock(quarters, seconds)


def midi_clock(path: Path, end_quarter: float) -> QuarterClock:
    """Clock of an imported score: the tempo (and its changes) of the MIDI that plays."""
    try:
        midi = mido.MidiFile(str(path))
    except (OSError, ValueError, EOFError) as error:
        raise ScoreTimingError("tempo-map-unreadable", str(error), path=str(path)) from error
    changes: dict[int, int] = {}
    for track in midi.tracks:
        ticks = 0
        for message in track:
            ticks += message.time
            if message.type == "set_tempo":
                changes[ticks] = message.tempo
    tempo = changes.get(0, DEFAULT_MIDI_TEMPO)
    quarters, seconds = [0.0], [0.0]
    for ticks in sorted(tick for tick in changes if tick > 0):
        quarter = ticks / midi.ticks_per_beat
        if quarter >= end_quarter:
            break
        seconds.append(seconds[-1] + (quarter - quarters[-1]) * tempo / 1_000_000)
        quarters.append(quarter)
        tempo = changes[ticks]
    seconds.append(seconds[-1] + (end_quarter - quarters[-1]) * tempo / 1_000_000)
    quarters.append(end_quarter)
    return QuarterClock(quarters, seconds)


def strip_repeat_suffix(element_id: str) -> str:
    """The id the element has in the SVG: Verovio appends `-rendN` to that of the notes of an unfolded repeat."""
    return REPEAT_SUFFIX.sub("", element_id)


class ScoreTiming:
    """What sounds at each second of the audio: active notes, start of each note and of each bar.

    With `notes` (those of notes.json that carry `score_id`, the Verovio element id) the notes come from there, so the
    staff lights up and jumps to the same notes the piano roll draws. Without them (a score built from the
    transcription) they come from Verovio's time map. The bars always come from the map, with the clock."""

    def __init__(self, timemap: Sequence[dict], clock: QuarterClock, notes: Sequence[dict] | None = None) -> None:
        self.clock = clock
        self._starts: dict[str, float] = {}
        self._times: list[float] = []
        self._changes: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        self.measures: list[tuple[str, float]] = []
        for entry in timemap:
            seconds = clock.seconds_at(float(entry["qstamp"]))
            if "measureOn" in entry:
                self.measures.append((entry["measureOn"], seconds))
            if notes is None:
                starting = tuple(entry.get("on", ()))
                ending = tuple(entry.get("off", ()))
                self._starts.update({note_id: seconds for note_id in starting})
                self._times.append(seconds)
                # A note that ends where it starts (a grace note without duration) never sounds.
                self._changes.append((ending, tuple(note_id for note_id in starting if note_id not in ending)))
        if notes is not None:
            self._read_notes(notes)
        self._measure_starts = dict(self.measures)
        self._measure_indices = {measure_id: index for index, (measure_id, _seconds) in enumerate(self.measures)}
        self._replayed = 0
        self._active: set[str] = set()
        self._snapshot: frozenset[str] = frozenset()

    def _read_notes(self, notes: Sequence[dict]) -> None:
        """One entry of the change for each instant at which some note starts or ends. A note without duration (end
        not after its start) keeps its start, to seek to it, but never sounds: start <= seconds < end."""
        events: dict[float, tuple[list[str], list[str]]] = {}
        for note in notes:
            note_id = note["score_id"]
            self._starts[note_id] = note["start"]
            self._starts.setdefault(strip_repeat_suffix(note_id), note["start"])
            if note["end"] <= note["start"]:
                continue
            events.setdefault(note["end"], ([], []))[0].append(note_id)
            events.setdefault(note["start"], ([], []))[1].append(note_id)
        for seconds in sorted(events):
            ending, starting = events[seconds]
            self._times.append(seconds)
            self._changes.append((tuple(ending), tuple(starting)))

    @property
    def end_seconds(self) -> float:
        return self._times[-1] if self._times else 0.0

    def active_ids(self, seconds: float) -> frozenset[str]:
        """The notes sounding at that instant; it returns the same object while they do not change."""
        target = bisect_right(self._times, seconds)
        if target == self._replayed:
            return self._snapshot
        if target < self._replayed:
            self._replayed = 0
            self._active.clear()
        for index in range(self._replayed, target):
            ending, starting = self._changes[index]
            self._active.difference_update(ending)
            self._active.update(starting)
        self._replayed = target
        self._snapshot = frozenset(self._active)
        return self._snapshot

    def start_seconds(self, element_id: str) -> float | None:
        """Audio second at which a note or a bar starts; None if the element does not sound."""
        start = self._starts.get(element_id)
        return self._measure_starts.get(element_id) if start is None else start

    def measure_index(self, element_id: str) -> int | None:
        """Position (from 0, in the order of the time map) of the bar with that id; None if it is not a bar."""
        index = self._measure_indices.get(element_id)
        return self._measure_indices.get(strip_repeat_suffix(element_id)) if index is None else index

    def onsets(self) -> list[float]:
        """The instants at which some note starts, in order."""
        return sorted({self._starts[note_id] for note_id in self._starts})


def interpolate_anchor(
        times: Sequence[float], anchors: Sequence[tuple[float, int]], seconds: float) -> tuple[float, int]:
    """Position (x, system) of an instant among the (x, system) points of each note start.

    Between two points of the same system it advances linearly with time, so the cursor does not jump from note to
    note; before the first it stays on it and between different systems it stays on the last point reached."""
    index = bisect_right(times, seconds) - 1
    if index < 0:
        return anchors[0]
    x, system = anchors[index]
    if index + 1 < len(times) and anchors[index + 1][1] == system and times[index + 1] > times[index]:
        progress = (seconds - times[index]) / (times[index + 1] - times[index])
        x += (anchors[index + 1][0] - x) * progress
    return x, system
