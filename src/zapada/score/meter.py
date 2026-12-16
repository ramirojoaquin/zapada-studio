"""One meter for the whole score: the bars of an export are laid over the beat map (zapada.score.beat_map) with a single
time signature, so a tracker that hears a downbeat every 2 beats in one passage and every 4 in the next does not write
a 2/4 bar next to a 4/4 one. Pure logic, without music21.

- The meter: 3 beats per bar when the detected downbeats are mostly 3 or 6 beats apart, otherwise 4 (a tracker that
  hears 2 beats per bar in a 4/4 song is reading half bars).
- The bar phase: a Viterbi path over the beats whose states are the position in the bar. A detected downbeat on a beat
  that is not the first of a bar costs 1, the first beat of a bar without a detected downbeat costs a little (the
  tracker often skips them) and starting a bar early (a short bar that shifts the phase) costs `PHASE_CHANGE_COST`, so
  the phase only moves when many downbeats ask for it. The beats before the first bar are the pickup.
- A squeezed beat: where the phase moves by an extra beat and 2 beats in a row of that bar are so short that together
  they last about 1 (`SQUEEZED_PAIR_LIMIT`), the tracker counted one beat too many in a break or a fill: the beat
  between them is dropped and the bar keeps the meter. A real bar of 5 beats keeps even beats and stays.
- The tempo marks: one at the start and another only where the tempo of the bars stays `TEMPO_CHANGE_RATIO` away from
  the last mark for `TEMPO_CHANGE_BARS` bars in a row.
- The playback tempo: a recording drifts away from any written tempo (a band speeds up and slows down by a few
  percent), so the score also carries a playback tempo that follows the beats. A bar keeps the tempo in effect while
  it ends within `PLAYBACK_DRIFT_SECONDS` of the recording; otherwise it gets the tempo that ends it exactly on the
  recording's bar line. Played back, the score stays with the recording all song long.
"""
from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import dataclass
from statistics import median

import numpy as np

from zapada.instruments.viterbi import cheapest_path

TRIPLE_METER = 3
DUPLE_METER = 4
TRIPLE_GAPS = frozenset({3, 6})
DUPLE_GAPS = frozenset({2, 4, 8})
MISSED_DOWNBEAT_COST = 1.0  # a detected downbeat that is not the first beat of a bar
UNMARKED_BAR_COST = 0.15  # the first beat of a bar where the tracker found no downbeat
PHASE_CHANGE_COST = 4.5  # a short bar that moves the bar phase
TEMPO_CHANGE_RATIO = 0.08
TEMPO_CHANGE_BARS = 4
PLAYBACK_DRIFT_SECONDS = 0.03  # how far a bar line of the score may play from the recording's
DOWNBEAT_REACH = 0.35  # fraction of the beat: a detected downbeat farther than this from every beat is ignored
HALF_BEAT_RANGE = (0.4, 0.6)  # an interval this fraction of the song's beat is half a beat (a doubled tempo)
DOUBLE_BEAT_RANGE = (1.7, 2.3)  # an interval this many times the song's beat is 2 beats (a halved tempo)
MIN_OCTAVE_RUN = 4  # intervals in a row that make a stretch of doubled or halved tempo
EARLY_ONSET_BEATS = 0.125  # a first note this early (half a sixteenth) belongs to the first beat, not to a pickup
SQUEEZED_PAIR_LIMIT = 1.6  # 2 beat intervals in a row that last less than this many beats hold one beat too many


@dataclass(frozen=True)
class BarGrid:
    """The beats (seconds, with the end of the last bar) and the bars as (first beat, beats): what the score builder
    quantizes with. `meter` is the beats per bar of every whole bar; a pickup and the bars that move the phase are
    shorter."""

    beats: list[float]
    bars: list[tuple[int, int]]
    meter: int

    @property
    def pickup_beats(self) -> int:
        """The beats of an opening bar shorter than the meter (0 without a pickup)."""
        first_length = self.bars[0][1] if self.bars else self.meter
        return first_length if first_length < self.meter else 0


def _runs(flags: list[bool]) -> list[tuple[int, int]]:
    """(first, end) of each run of True of at least MIN_OCTAVE_RUN items."""
    runs = []
    start = None
    for index, flag in enumerate([*flags, False]):
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            if index - start >= MIN_OCTAVE_RUN:
                runs.append((start, index))
            start = None
    return runs


def fix_tempo_octaves(beats: list[float]) -> list[float]:
    """A tracker that counts twice as many beats (or half) for a stretch of the song writes those bars at double (or
    half) tempo. The stretches whose intervals are about half the song's beat lose every other beat, and those about
    twice it get one beat in the middle of each interval."""
    if len(beats) < MIN_OCTAVE_RUN + 2:
        return list(beats)
    intervals = np.diff(np.asarray(beats, dtype=float))
    typical = float(np.median(intervals))
    ratios = intervals / typical
    halves = _runs([HALF_BEAT_RANGE[0] <= ratio <= HALF_BEAT_RANGE[1] for ratio in ratios])
    doubles = _runs([DOUBLE_BEAT_RANGE[0] <= ratio <= DOUBLE_BEAT_RANGE[1] for ratio in ratios])
    dropped = {start + 1 + step for start, end in halves for step in range(0, end - start - 1, 2)}
    added = [(beats[index] + beats[index + 1]) / 2 for start, end in doubles for index in range(start, end)]
    kept = [beat for index, beat in enumerate(beats) if index not in dropped]
    return sorted(kept + added)


def downbeat_positions(beats: list[float], downbeats: list[float]) -> list[int]:
    """The index of the beat each detected downbeat falls on; those far from every beat are left out."""
    times = np.asarray(beats, dtype=float)
    positions: list[int] = []
    for downbeat in downbeats:
        index = int(np.argmin(np.abs(times - downbeat)))
        neighbours = np.diff(times[max(index - 1, 0):index + 2])
        reach = DOWNBEAT_REACH * float(np.median(neighbours)) if len(neighbours) else 0.0
        if abs(times[index] - downbeat) <= reach and (not positions or index > positions[-1]):
            positions.append(index)
    return positions


def choose_meter(positions: list[int]) -> int:
    """3 when the gaps between downbeats are mostly 3 or 6 beats, otherwise 4."""
    gaps = Counter(second - first for first, second in itertools.pairwise(positions))
    triple = sum(count for gap, count in gaps.items() if gap in TRIPLE_GAPS)
    duple = sum(count for gap, count in gaps.items() if gap in DUPLE_GAPS)
    return TRIPLE_METER if triple > duple else DUPLE_METER


def bar_phases(beat_count: int, positions: list[int], meter: int) -> list[int]:
    """The position in its bar (0 is the first beat) of each beat, along the cheapest path."""
    if beat_count == 0:
        return []
    is_downbeat = np.zeros(beat_count, dtype=bool)
    is_downbeat[[position for position in positions if position < beat_count]] = True
    states = [[(index, phase) for phase in range(meter)] for index in range(beat_count)]

    def event_cost(state: tuple[int, int]) -> float:
        index, phase = state
        if is_downbeat[index]:
            return 0.0 if phase == 0 else MISSED_DOWNBEAT_COST
        return UNMARKED_BAR_COST if phase == 0 else 0.0

    def transition_cost(previous: tuple[int, int], state: tuple[int, int]) -> float:
        expected = (previous[1] + 1) % meter
        if state[1] == expected:
            return 0.0
        return PHASE_CHANGE_COST if state[1] == 0 else float("inf")

    chosen = cheapest_path(states, event_cost, transition_cost)
    return [states[index][choice][1] for index, choice in enumerate(chosen)]


def bars_from_phases(phases: list[int]) -> list[tuple[int, int]]:
    """(first beat, beats) of each bar: a bar starts at every phase 0, and the beats before the first one are the
    pickup."""
    starts = [index for index, phase in enumerate(phases) if phase == 0]
    if not starts or starts[0] > 0:
        starts = [0, *starts]
    ends = [*starts[1:], len(phases)]
    return [(start, end - start) for start, end in zip(starts, ends, strict=True) if end > start]


def merge_short_bars(bars: list[tuple[int, int]], meter: int) -> list[tuple[int, int]]:
    """A bar in the middle that is half the meter or less (a phase shift of 1 beat in 4/4) joins the bar before it, so
    the score has one 5/4 bar instead of a 1/4 one. The first bar (a pickup) and the last one (closed to the meter by
    `extend_to`) stay."""
    merged: list[tuple[int, int]] = []
    for index, (start, length) in enumerate(bars):
        is_middle = 0 < index < len(bars) - 1 and (index > 1 or bars[0][1] >= meter)
        if is_middle and length * 2 <= meter:
            previous_start, previous_length = merged[-1]
            merged[-1] = (previous_start, previous_length + length)
        else:
            merged.append((start, length))
    return merged


def drop_squeezed_beats(beats: list[float], bars: list[tuple[int, int]],
                        meter: int) -> tuple[list[float], list[tuple[int, int]]]:
    """In each bar one beat longer than the meter, drops the beat between the 2 shortest intervals in a row when they
    last less than `SQUEEZED_PAIR_LIMIT` beats together: the bar keeps the meter and the beats after it move back one
    place."""
    typical = float(np.median(np.diff(beats)))
    dropped: set[int] = set()
    for start, length in bars:
        end = start + length
        if length != meter + 1 or end >= len(beats):
            continue
        pairs = [(beats[index + 1] - beats[index - 1], index) for index in range(start + 1, end)]
        span, index = min(pairs)
        if span < SQUEEZED_PAIR_LIMIT * typical:
            dropped.add(index)
    if not dropped:
        return beats, bars
    kept = [time for index, time in enumerate(beats) if index not in dropped]
    shifted = []
    for start, length in bars:
        before = sum(1 for index in dropped if index <= start)
        inside = sum(1 for index in dropped if start < index < start + length)
        shifted.append((start - before, length - inside))
    return kept, shifted


def extend_to(beats: list[float], bars: list[tuple[int, int]], meter: int,
              end_time: float) -> tuple[list[float], list[tuple[int, int]]]:
    """Closes the last bar to the whole meter and adds whole bars, at the last beat interval, until `end_time` (the end
    of the last note) is covered. The returned beats end with the end of the last bar."""
    beats = list(beats)
    bars = list(bars)
    step = beats[-1] - beats[-2]
    last_start, last_length = bars[-1]
    if last_length < meter and len(bars) > 1 and beats[last_start] >= end_time:
        bars.pop()
    elif last_length < meter and len(bars) > 1:
        bars[-1] = (last_start, meter)
    while True:
        end_index = bars[-1][0] + bars[-1][1]
        while len(beats) <= end_index:
            beats.append(beats[-1] + step)
        if beats[end_index] >= end_time:
            return beats[:end_index + 1], bars
        bars.append((end_index, meter))


def prepend_beats(beats: list[float], start_time: float) -> tuple[list[float], int]:
    """Adds beats before the first one, at its interval, until `start_time` (the first note) is covered; returns the
    beats and how many were added. A note just before the first beat (`EARLY_ONSET_BEATS`) is played on it and adds
    no pickup."""
    step = beats[1] - beats[0]
    added = 0
    while beats[0] - EARLY_ONSET_BEATS * step > start_time:
        beats = [beats[0] - step, *beats]
        added += 1
    return beats, added


def build_bar_grid(beats: list[float], downbeats: list[float], start_time: float | None = None,
                   end_time: float | None = None, meter: int | None = None) -> BarGrid:
    """The bars of a score over the repaired beats of the beat map and the tracker's downbeats; `start_time` and
    `end_time` extend the grid so the first and the last note fit; `meter` forces the beats per bar."""
    if len(beats) < 2:
        raise ValueError("a bar grid needs at least 2 beats")
    beats = fix_tempo_octaves(beats)
    positions = downbeat_positions(beats, downbeats)
    chosen_meter = meter or choose_meter(positions)
    beats, added = prepend_beats(list(beats), beats[0] if start_time is None else start_time)
    positions = [position + added for position in positions]
    phases = bar_phases(len(beats) - 1, positions, chosen_meter)
    beats, bars = drop_squeezed_beats(beats, merge_short_bars(bars_from_phases(phases), chosen_meter), chosen_meter)
    grid_beats, grid_bars = extend_to(beats, bars, chosen_meter, beats[-1] if end_time is None else end_time)
    return BarGrid(grid_beats, grid_bars, chosen_meter)


def bar_tempos(grid: BarGrid) -> list[float]:
    """The tempo of each bar in beats per minute."""
    tempos = []
    for start, length in grid.bars:
        end = min(start + length, len(grid.beats) - 1)
        seconds = grid.beats[end] - grid.beats[start]
        tempos.append(60.0 * (end - start) / seconds if seconds > 0 and end > start else 0.0)
    return tempos


def tempo_marks(grid: BarGrid) -> list[tuple[int, int]]:
    """(bar index, beats per minute): the first bar's tempo (the median of the first bars) and a new mark only where
    the tempo stays changed for a while."""
    tempos = bar_tempos(grid)
    valid = [tempo for tempo in tempos if tempo > 0]
    if not valid:
        return []
    opening = median(valid[:TEMPO_CHANGE_BARS * 2] or valid)
    marks = [(0, round(opening))]
    current = opening
    index = 1
    while index + TEMPO_CHANGE_BARS <= len(tempos):
        window = [tempo for tempo in tempos[index:index + TEMPO_CHANGE_BARS] if tempo > 0]
        if len(window) == TEMPO_CHANGE_BARS and all(abs(tempo - current) / current >= TEMPO_CHANGE_RATIO
                                                    and (tempo - current) * (window[0] - current) > 0
                                                    for tempo in window):
            current = median(window)
            marks.append((index, round(current)))
            index += TEMPO_CHANGE_BARS
            continue
        index += 1
    return marks


def playback_tempos(grid: BarGrid) -> dict[int, float]:
    """Bar index: beats per minute (2 decimals) where the playback tempo changes so the score plays with the recording
    (see the module notes); the first bar always has one."""
    tempos: dict[int, float] = {}
    current = 0.0
    played = grid.beats[0]
    for index, (start, length) in enumerate(grid.bars):
        end = min(start + length, len(grid.beats) - 1)
        if end <= start:
            continue
        target = grid.beats[end]
        if not current or abs(played + 60.0 * (end - start) / current - target) > PLAYBACK_DRIFT_SECONDS:
            current = round(60.0 * (end - start) / (target - played), 2)
            tempos[index] = current
        played += 60.0 * (end - start) / current
    return tempos
