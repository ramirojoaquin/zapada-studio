"""The beat map: the one grid of beats and bars that the metronome, the bar lines of the viewers, the MIDI export and
the score draft share.

It starts from what a beat tracker gives (beats and downbeats in seconds, `analysis/beats.json`) and from the
sections of the song (`analysis/structure.json`), and builds the beat grid:

- per section, an isolated tracker error is repaired (an interval about twice the local one gets a beat inserted, one
  about half of it loses one);
- the jitter is smoothed with a local fit over a few beats that never crosses a section boundary, so rubato and
  the tempo jumps between sections stay;
- the accents come from the downbeats with the meter of each section (the most common beats per bar of its downbeats);
- 2 or more downbeats marked by hand win: the bar starts exactly there and the inner beats are the detected ones.

Without Qt: the engine of the score (which runs in its own process) and the audio layer import it.
"""
from __future__ import annotations

import itertools
import json
import logging
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import numpy as np

from zapada.errors import CodedError
from zapada.files import write_text_atomically
from zapada.formats import BEATS_VERSION
from zapada.structure.document import read_structure_file

logger = logging.getLogger(__name__)

SOURCE_BEAT_THIS = "beat_this"
DEFAULT_METER = 4
MIN_METER = 2  # two downbeats closer than this are a tracker error, not a bar
NEIGHBOUR_INTERVALS = 4  # intervals on each side that say what the local beat length is
LONG_INTERVAL_RATIO = 1.7  # an interval this many times the local one has lost beats
SHORT_INTERVAL_RATIO = 0.6  # an interval this fraction of the local one has an extra beat
MIN_NEIGHBOURS = 2
FIT_BEATS = 7  # beats of the local fit
FIT_DEGREE = 2  # a straight line lags behind a tempo that keeps changing; a parabola follows it
MIN_BEATS_TO_FIT = 4
DOWNBEAT_REACH = 0.5  # a downbeat further than this fraction of a beat from every beat does not count
INNER_BEAT_MARGIN = 0.3  # fraction of the beat: a detected beat this close to the bar edge does not count as inner


@dataclass(frozen=True)
class BeatsDocument:
    """What `analysis/beats.json` holds: the tracker's beats and downbeats, in seconds."""

    source: str
    beats: list[float]
    downbeats: list[float]


@dataclass(frozen=True)
class BeatMap:
    """The beat grid: beats in seconds, sorted, and which of them start a bar."""

    beats: np.ndarray
    is_downbeat: np.ndarray

    def __len__(self) -> int:
        return len(self.beats)

    @property
    def downbeats(self) -> list[float]:
        return [float(value) for value in self.beats[self.is_downbeat]]


@dataclass(frozen=True)
class DownbeatBars:
    """Bars delimited by marked downbeats: `boundaries` are the starts of the bars plus the end of the last one; each
    bar has its beats per bar and the detected beats inside it (None: spread evenly)."""

    boundaries: list[float]
    numerators: list[int]
    inner_beats: list[list[float] | None]
    continued: int  # bars after the last marked downbeat that come from the detected downbeats


def read_beats_file(path: Path) -> BeatsDocument | None:
    """`analysis/beats.json`; None if it does not exist. A file that is not understood raises `beats-unreadable`."""
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        beats = [float(value) for value in document["beats"]]
        downbeats = [float(value) for value in document["downbeats"]]
        source = str(document.get("source", SOURCE_BEAT_THIS))
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CodedError("beats-unreadable", str(error), path=str(path)) from error
    return BeatsDocument(source, beats, downbeats)


def write_beats_file(path: Path, beats: list[float], downbeats: list[float], source: str = SOURCE_BEAT_THIS) -> None:
    payload = {"version": BEATS_VERSION, "source": source, "beats": [round(value, 4) for value in beats],
               "downbeats": [round(value, 4) for value in downbeats]}
    write_text_atomically(path, json.dumps(payload))


def read_section_edges(path: Path | None) -> list[float]:
    """The times where a section of `analysis/structure.json` starts, except the first; empty if there is no file. A
    structure that cannot be read does not stop the beat: it only loses the sections."""
    if path is None or not path.is_file():
        return []
    try:
        sections = read_structure_file(path).sections
    except CodedError as error:
        logger.warning("The sections of %s are not used for the beat map: %s", path, error)
        return []
    return [section.start for section in sections[1:]]


def _local_interval(times: list[float], index: int) -> float | None:
    """Median of the intervals around the one that starts at `index`, without it."""
    low = max(0, index - NEIGHBOUR_INTERVALS)
    high = min(len(times) - 1, index + NEIGHBOUR_INTERVALS + 1)
    neighbours = [times[position + 1] - times[position] for position in range(low, high) if position != index]
    return median(neighbours) if len(neighbours) >= MIN_NEIGHBOURS else None


def repair_beats(beats: list[float]) -> list[float]:
    """Inserts the beats a tracker skipped (an interval about 2, 3... times the local one) and drops the extra ones (an
    interval about half the local one, dropping the beat whose removal leaves the interval closest to the local)."""
    times = list(beats)
    index = 0
    while index < len(times) - 1:
        local = _local_interval(times, index)
        interval = times[index + 1] - times[index]
        if local is None or local <= 0:
            index += 1
            continue
        ratio = interval / local
        if ratio >= LONG_INTERVAL_RATIO:
            parts = round(ratio)
            start = times[index]
            times[index + 1:index + 1] = [start + interval * step / parts for step in range(1, parts)]
            index += parts
        elif ratio <= SHORT_INTERVAL_RATIO:
            options = []
            if index + 2 < len(times):
                options.append((abs(np.log((times[index + 2] - times[index]) / local)), index + 1))
            if index >= 1:
                options.append((abs(np.log((times[index + 1] - times[index - 1]) / local)), index))
            if not options:
                index += 1
                continue
            del times[min(options)[1]]
            index = max(0, index - 1)
        else:
            index += 1
    return times


def smooth_beats(beats: list[float]) -> list[float]:
    """Each beat is replaced by the value of the curve fitted to the `FIT_BEATS` beats around it (a parabola, so a tempo
    that speeds up or slows down is not flattened): the jitter of the tracker goes away and the rubato stays."""
    if len(beats) < MIN_BEATS_TO_FIT:
        return list(beats)
    times = np.asarray(beats, dtype=np.float64)
    width = min(FIT_BEATS, len(times))
    offsets = np.arange(width)
    smoothed = np.empty(len(times))
    for index in range(len(times)):
        first = int(min(max(index - width // 2, 0), len(times) - width))
        window = times[first:first + width]
        smoothed[index] = np.polyval(np.polyfit(offsets, window, FIT_DEGREE), index - first)
    return [float(value) for value in smoothed]


def _sections_of(beats: list[float], edges: list[float]) -> list[tuple[int, int]]:
    """Index ranges of the beats of each section (an edge at a time starts a new one); empty sections are left out."""
    cuts = [0, *(int(np.searchsorted(beats, edge, side="left")) for edge in sorted(edges)), len(beats)]
    return [(first, last) for first, last in itertools.pairwise(cuts) if last > first]


def _snap_downbeats(beats: list[float], downbeats: list[float]) -> list[int]:
    """Index of the beat of each downbeat; the ones with no beat nearby and the repeated ones are left out."""
    times = np.asarray(beats)
    snapped: list[int] = []
    for downbeat in sorted(downbeats):
        position = int(np.clip(np.searchsorted(times, downbeat), 1, len(times) - 1))
        index = position if abs(times[position] - downbeat) < abs(times[position - 1] - downbeat) else position - 1
        reach = DOWNBEAT_REACH * (times[min(index + 1, len(times) - 1)] - times[max(index - 1, 0)]) / 2
        if abs(times[index] - downbeat) <= reach and (not snapped or index > snapped[-1]):
            snapped.append(index)
    return snapped


def _meter_of(positions: list[int], fallback: int) -> int:
    gaps = Counter(second - first for first, second in itertools.pairwise(positions) if second - first >= MIN_METER)
    return gaps.most_common(1)[0][0] if gaps else fallback


def _accent_positions(positions: list[int], first: int, last: int, meter: int) -> list[int]:
    """The beats of [first, last) that start a bar: the detected downbeats of the section, the bars they skipped (a gap
    that is a whole number of bars), the bars before the first one back to the start of the section and the bars after
    the last one up to its end."""
    if not positions:
        return list(range(first, last, meter))
    accents = list(range(positions[0] - meter, first - 1, -meter))[::-1]
    for start, end in itertools.pairwise(positions):
        accents.append(start)
        if (end - start) % meter == 0:
            accents.extend(range(start + meter, end, meter))
    accents.append(positions[-1])
    accents.extend(range(positions[-1] + meter, last, meter))
    return accents


def _smoothed_beats_by_section(beats: list[float], edges: list[float]) -> tuple[list[float], list[tuple[int, int]]]:
    """The repaired and smoothed beats and the index range of each section in them."""
    repaired: list[float] = []
    ranges: list[tuple[int, int]] = []
    for first, last in _sections_of(beats, edges):
        section = smooth_beats(repair_beats(beats[first:last]))
        ranges.append((len(repaired), len(repaired) + len(section)))
        repaired.extend(section)
    return repaired, ranges


def _detected_bars(beats: list[float], ranges: list[tuple[int, int]], downbeats: list[float]) -> np.ndarray:
    snapped = _snap_downbeats(beats, downbeats)
    overall = _meter_of(snapped, DEFAULT_METER)
    is_downbeat = np.zeros(len(beats), dtype=bool)
    for first, last in ranges:
        positions = [index for index in snapped if first <= index < last]
        meter = _meter_of(positions, overall)
        is_downbeat[_accent_positions(positions, first, last, meter)] = True
    return is_downbeat


def bars_from_downbeats(taps: list[float], tracked_beats: list[float], tracked_downbeats: list[float]) -> DownbeatBars:
    """The marked downbeats are exact bar starts (the first is bar 1). The beats inside a bar come from the tracking;
    after the last marked one it continues with the detected downbeats."""
    if len(taps) < 2:
        raise CodedError("downbeats-too-few")
    if len(tracked_beats) < 2:
        raise CodedError("beats-missing")
    tracked = np.asarray(tracked_beats)
    global_period = float(np.median(np.diff(tracked)))
    last_tap_period = taps[-1] - taps[-2]
    continuation = [value for value in tracked_downbeats if value > taps[-1] + 0.5 * last_tap_period]
    starts = list(taps) + continuation
    final_end = starts[-1] + (starts[-1] - starts[-2])
    boundaries = [*starts, final_end]
    numerators: list[int] = []
    inner_beats: list[list[float] | None] = []
    for start, end in itertools.pairwise(boundaries):
        inside = tracked[(tracked >= start) & (tracked <= end)]
        period = float(np.median(np.diff(inside))) if len(inside) >= 3 else global_period
        numerators.append(max(1, round((end - start) / period)))
        margin = INNER_BEAT_MARGIN * period
        inner = tracked[(tracked > start + margin) & (tracked < end - margin)]
        inner_beats.append([float(value) for value in inner])
    numerators[-1] = numerators[-2]
    inner_beats[-1] = None
    return DownbeatBars(boundaries, numerators, inner_beats, len(continuation))


def grid_from_bars(bars: DownbeatBars) -> tuple[list[float], list[tuple[int, int]]]:
    """Beats and bars (first beat, beats) from the bar starts and the beats inside each; a bar whose detected beats do
    not add up to its beats per bar is split evenly."""
    beats: list[float] = []
    measures: list[tuple[int, int]] = []
    for index, numerator in enumerate(bars.numerators):
        start, end = bars.boundaries[index], bars.boundaries[index + 1]
        inner = bars.inner_beats[index]
        if inner is None or len(inner) != numerator - 1:
            inner = [start + (end - start) * step / numerator for step in range(1, numerator)]
        measures.append((len(beats), numerator))
        beats.append(start)
        beats.extend(inner)
    beats.append(bars.boundaries[-1])
    return beats, measures


def read_work_beat_map(beats_file: Path, structure_file: Path | None,
                       marked_downbeats: list[float] | None = None) -> BeatMap | None:
    """The beat map of a work: `analysis/beats.json`, cut by the sections of `structure_file` and with the bars marked
    by hand. None if the beats were not detected yet or are too few. A file that is not understood raises
    `beats-unreadable`."""
    document = read_beats_file(beats_file)
    if document is None:
        return None
    return build_beat_map(document.beats, document.downbeats, read_section_edges(structure_file), marked_downbeats)


def build_beat_map(beats: list[float], downbeats: list[float], section_edges: list[float] | None = None,
                   marked_downbeats: list[float] | None = None) -> BeatMap | None:
    """The beat map of a tracking; None if it has too few beats to be a grid. `section_edges` are the times where a
    section starts (except the first); `marked_downbeats` are the bars marked by hand, which win when there are 2 or
    more."""
    if len(beats) < 2:
        return None
    repaired, ranges = _smoothed_beats_by_section(sorted(beats), section_edges or [])
    if len(repaired) < 2:
        return None
    is_downbeat = _detected_bars(repaired, ranges, downbeats)
    marked = sorted(marked_downbeats or [])
    if len(marked) < 2:
        return BeatMap(np.asarray(repaired), is_downbeat)
    detected_bars = [float(repaired[index]) for index in np.flatnonzero(is_downbeat)]
    grid, measures = grid_from_bars(bars_from_downbeats(marked, repaired, detected_bars))
    is_marked = np.zeros(len(grid), dtype=bool)
    is_marked[[start for start, _ in measures]] = True
    return BeatMap(np.asarray(grid), is_marked)
