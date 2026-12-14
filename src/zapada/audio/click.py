"""Click and count-in without Qt: the work's beat grid and the synthesizer that adds them to the mixer's output.

The grid is in work seconds (not output seconds), so a change in the work's tempo or in the playback speed does not
shift it: each block's click is placed by the position and speed the pipeline reports. It runs in the mixer's process
(zapada.audio.mix_host), inside the audio callback: only numpy, without blocking, and without allocating memory per
block (the working buffer only grows if a block longer than all the previous ones arrives)."""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.errors import CodedError
from zapada.score.beat_map import build_beat_map, read_beats_file, read_section_edges

DEFAULT_BEATS_PER_MEASURE = 4
MIN_BPM = 20.0
MAX_BPM = 300.0
FALLBACK_BEAT_SECONDS = 0.5
CLICK_SECONDS = 0.025
ACCENT_HZ = 1500.0
BEAT_HZ = 1000.0
CLICK_PEAK = 0.6
DEFAULT_CLICK_VOLUME_PERCENT = 80
MAX_COUNT_IN_BARS = 2


@dataclass(frozen=True)
class ClickSettings:
    """Click and count-in settings; everything off by default."""

    is_enabled: bool = False
    volume_percent: int = DEFAULT_CLICK_VOLUME_PERCENT
    is_muted: bool = False
    count_in_bars: int = 0
    bpm: float | None = None  # None: the grid comes from the work's bars


@dataclass(frozen=True)
class ClickGrid:
    """The work's beats in seconds, sorted; `is_accent` marks the first beat of each bar."""

    times: np.ndarray
    is_accent: np.ndarray

    def __len__(self) -> int:
        return len(self.times)

    def beat_seconds_at(self, seconds: float) -> float:
        """Duration of a beat in the work (seconds) at the given position: that of the next beat, or the last one's."""
        if len(self.times) < 2:
            return FALLBACK_BEAT_SECONDS
        index = int(np.searchsorted(self.times, seconds, side="right"))
        index = min(max(index, 1), len(self.times) - 1)
        return max(1e-3, float(self.times[index] - self.times[index - 1]))

    def measure_beats_at(self, seconds: float) -> int:
        """Beats of the bar that contains `seconds` (or the nearest one with an accent); 4 if the grid does not tell
        them apart."""
        accents = np.flatnonzero(self.is_accent)
        if len(accents) < 2:
            return DEFAULT_BEATS_PER_MEASURE
        index = int(np.searchsorted(self.times, seconds, side="right")) - 1
        position = int(np.searchsorted(accents, max(index, 0), side="right"))
        position = min(max(position, 1), len(accents) - 1)
        return int(accents[position] - accents[position - 1])

    def beats_between(self, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
        """Times and accents of the beats in [start, end)."""
        low = int(np.searchsorted(self.times, start, side="left"))
        high = int(np.searchsorted(self.times, end, side="left"))
        return self.times[low:high], self.is_accent[low:high]


def grid_from_bpm(bpm: float, duration: float, offset: float = 0.0,
                  beats_per_measure: int = DEFAULT_BEATS_PER_MEASURE) -> ClickGrid:
    """Fixed-tempo grid: one beat every 60/bpm from `offset` to the end of the work."""
    interval = 60.0 / min(MAX_BPM, max(MIN_BPM, bpm))
    count = max(1, int((duration - offset) / interval) + 1)
    times = offset + interval * np.arange(count)
    return ClickGrid(times, np.arange(count) % beats_per_measure == 0)


def grid_from_downbeats(downbeats: list[float], duration: float,
                        beats_per_measure: int = DEFAULT_BEATS_PER_MEASURE) -> ClickGrid | None:
    """Grid of the downbeats marked by hand: each bar is split into equal parts and, after the last one, it continues
    with the previous one's length. With fewer than 2 bars there is no tempo to follow."""
    ordered = sorted(downbeats)
    if len(ordered) < 2:
        return None
    last_length = ordered[-1] - ordered[-2]
    bounds = [*ordered, max(duration, ordered[-1] + last_length)]
    times: list[float] = []
    accents: list[bool] = []
    for start, end in itertools.pairwise(bounds):
        for step in range(beats_per_measure):
            times.append(start + (end - start) * step / beats_per_measure)
            accents.append(step == 0)
    return ClickGrid(np.array(times), np.array(accents, dtype=bool))


def read_tempo_grid_file(path: Path) -> ClickGrid | None:
    """Grid of `score/<source>.tempo.json` (detected beats and bars); None if the file does not exist or carries no
    beats. A file that is not understood raises `tempo-map-unreadable`."""
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        beats = np.array([float(value) for value in document["beats"]], dtype=np.float64)
        starts = [int(entry["start_beat"]) for entry in document["measures"]]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CodedError("tempo-map-unreadable", str(error), path=str(path)) from error
    if len(beats) < 2:
        return None
    is_accent = np.zeros(len(beats), dtype=bool)
    is_accent[[start for start in starts if 0 <= start < len(beats)]] = True
    return ClickGrid(beats, is_accent)


def grid_from_beat_map(beats_file: Path, structure_file: Path | None, downbeats: list[float]) -> ClickGrid | None:
    """Grid of the beat map of `analysis/beats.json` (repaired and smoothed per section of `structure_file`, bars from
    the meter of each section). Bars marked by hand, 2 or more, start exactly where they were marked. None if the file
    does not exist or has too few beats. A file that is not understood raises `beats-unreadable`."""
    document = read_beats_file(beats_file)
    if document is None:
        return None
    beat_map = build_beat_map(document.beats, document.downbeats, read_section_edges(structure_file), downbeats)
    if beat_map is None:
        return None
    return ClickGrid(beat_map.beats, beat_map.is_downbeat)


def build_click_grid(bpm: float | None, downbeats: list[float], tempo_paths: list[Path], duration: float,
                     beats_file: Path | None = None, structure_file: Path | None = None) -> ClickGrid | None:
    """The click's grid: the fixed tempo the person asked for; otherwise the beat map of the detected beats, with the
    bars marked by hand when there are some; otherwise the bars marked by hand alone; otherwise the work's tempo map (a
    score step's). None when the work has nowhere to get the beat from."""
    if bpm:
        return grid_from_bpm(bpm, duration)
    if beats_file is not None:
        detected = grid_from_beat_map(beats_file, structure_file, downbeats)
        if detected is not None:
            return detected
    manual = grid_from_downbeats(downbeats, duration)
    if manual is not None:
        return manual
    for path in tempo_paths:
        grid = read_tempo_grid_file(path)
        if grid is not None:
            return grid
    return None


def synthesize_click(sample_rate: int, frequency: float) -> np.ndarray:
    """A short hit: sine with exponential decay and a 1 ms attack so it does not pop."""
    frames = int(CLICK_SECONDS * sample_rate)
    moments = np.arange(frames) / sample_rate
    envelope = np.exp(-moments * 5.0 / CLICK_SECONDS)
    attack = int(0.001 * sample_rate)
    envelope[:attack] *= np.linspace(0.0, 1.0, attack)
    return (CLICK_PEAK * envelope * np.sin(2.0 * np.pi * frequency * moments)).astype(np.float32)


class ClickTrack:
    """Adds the click to an output block and plays the count-in. Hits that do not end within the block continue in the
    next."""

    def __init__(self, sample_rate: int) -> None:
        self.sample_rate = sample_rate
        self.is_enabled = False
        self.gain = 1.0
        self._grid: ClickGrid | None = None
        self._loop: tuple[float, float] | None = None
        self._accent = synthesize_click(sample_rate, ACCENT_HZ)
        self._beat = synthesize_click(sample_rate, BEAT_HZ)
        # What the strokes started in a block leave for the next ones: `_tail_frames` frames of `_tail` still sound.
        self._tail = np.zeros(max(len(self._accent), len(self._beat)), dtype=np.float32)
        self._tail_frames = 0
        self._work = np.zeros(0, dtype=np.float32)
        self._count_in: tuple[int, int, int] | None = None  # (beats, frames per beat, beats per bar)
        self._count_in_frame = 0

    def set_grid(self, grid: ClickGrid | None) -> None:
        self._grid = grid

    def set_loop(self, start: float | None, end: float | None) -> None:
        self._loop = (start, end) if start is not None and end is not None and end > start else None

    def reset(self) -> None:
        """Cuts what was sounding (a jump or the pause)."""
        self._tail_frames = 0

    def is_counting_in(self) -> bool:
        return self._count_in is not None

    def start_count_in(self, bars: int, position: float, speed: float) -> bool:
        """Builds `bars` bars of count-in with the tempo the work has at `position`, at the playback speed. Returns
        False if there is no grid to get the beat from (there is no count)."""
        if self._grid is None or len(self._grid) == 0 or bars <= 0:
            return False
        per_measure = self._grid.measure_beats_at(position)
        frames_per_beat = max(1, round(self._grid.beat_seconds_at(position) / speed * self.sample_rate))
        self._count_in = (bars * per_measure, frames_per_beat, per_measure)
        self._count_in_frame = 0
        return True

    def cancel_count_in(self) -> None:
        self._count_in = None
        self.reset()

    def render_count_in(self, out: np.ndarray, start: int) -> int:
        """Plays the count-in into `out` from frame `start` and returns how many frames it took; when the count ends
        it stops being active and the output continues with the playback at the next frame."""
        if self._count_in is None:
            return 0
        beats, frames_per_beat, per_measure = self._count_in
        total = beats * frames_per_beat
        used = min(out.shape[1] - start, total - self._count_in_frame)
        clicks = []
        first = -(-self._count_in_frame // frames_per_beat)
        for beat in range(first, beats):
            offset = beat * frames_per_beat - self._count_in_frame
            if offset >= used:
                break
            clicks.append((start + offset, beat % per_measure == 0))
        self._mix(out, clicks)
        self._count_in_frame += used
        if self._count_in_frame >= total:
            self._count_in = None
        return used

    def beat_seconds_at(self, seconds: float) -> float:
        return self._grid.beat_seconds_at(seconds) if self._grid is not None else FALLBACK_BEAT_SECONDS

    def render(self, out: np.ndarray, position: float, speed: float, start: int = 0) -> None:
        """Adds to `out` (channels x frames) the work's beats that fall in the block from frame `start`: the block
        starts at `position` (work seconds) and advances `speed` work seconds per output second. The pipeline's A-B
        loop returns from B to A within the block."""
        if not self.is_enabled or self.gain <= 0.0 or self._grid is None:
            self.reset()
            return
        self._mix(out, self._clicks_in_block(out.shape[1] - start, position, speed, start))

    def _mix(self, out: np.ndarray, clicks: list[tuple[int, bool]]) -> None:
        if not clicks and not self._tail_frames:
            return
        frames = out.shape[1]
        length = frames + len(self._tail)
        if len(self._work) < length:
            self._work = np.zeros(length, dtype=np.float32)
        work = self._work[:length]
        work.fill(0.0)
        work[:self._tail_frames] += self._tail[:self._tail_frames]
        end = self._tail_frames
        for offset, is_accent in clicks:
            wave = self._accent if is_accent else self._beat
            work[offset:offset + len(wave)] += wave
            end = max(end, offset + len(wave))
        block = work[:frames]
        block *= self.gain
        out += block
        self._tail_frames = max(0, end - frames)
        self._tail[:self._tail_frames] = work[frames:frames + self._tail_frames]

    def _clicks_in_block(self, frames: int, position: float, speed: float, start: int) -> list[tuple[int, bool]]:
        span = frames * speed / self.sample_rate
        segments: list[tuple[float, float, float]] = []  # (start in the work, end in the work, offset in frames)
        if self._loop is not None and self._loop[0] <= position < self._loop[1] < position + span:
            first = self._loop[1] - position
            segments.append((position, self._loop[1], 0.0))
            segments.append((self._loop[0], self._loop[0] + span - first, first / speed * self.sample_rate))
        else:
            segments.append((position, position + span, 0.0))
        clicks = []
        for begin, end, shift in segments:
            times, accents = self._grid.beats_between(begin, end)
            for moment, is_accent in zip(times, accents, strict=True):
                offset = round((moment - begin) / speed * self.sample_rate + shift)
                clicks.append((start + min(max(offset, 0), frames - 1), bool(is_accent)))
        return clicks
