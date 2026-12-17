"""Glides (glissando, portamento, slide) of a one-line part, from its continuous pitch curve.

A glide is a stretch where the pitch moves continuously from one note to another without a new attack: a violinist's
shift, a trombone's slide, a singer's portamento. SwiftF0 gives the pitch every 16 ms with its confidence
(`pitch_curve`, docs/formats.md, a frame without a confident pitch is null); here the curve is read like a person reads
a pitch track:

- The settled pitch of each frame is the median of the curve over SETTLE_SECONDS (about one vibrato cycle, so a
  vibrato, which swings around one pitch, settles on it). A plateau is a run of at least MIN_PLATEAU_SECONDS whose
  settled pitch stays within PLATEAU_TOLERANCE of one semitone; its center is the median of its pitch.
- Between 2 consecutive plateaus of different semitones, the glide goes from the last frame where the curve is still
  within EDGE_TOLERANCE of the first center to the first one where it reaches the second. It counts when the interval
  is MIN_INTERVAL to MAX_INTERVAL semitones, it lasts MIN_SECONDS to MAX_SECONDS and every frame has a confident pitch
  (no new attack: the curve has no gap), it never goes back more than MAX_BACKTRACK, its frames of at most GRADUAL_STEP
  move it at least MIN_GRADUAL semitones (a jump with a slow tracker on both sides is not a glide), it jumps more than
  JUMP_STEP at most MAX_JUMPS times and it never stops on the way (a slurred scale stops on each semitone, `has_stop`).

The audio measures of zapada.transcription.held_notes (broadband flux, level dip) do not tell a glide from a new
attack on a separated track: on a real violin its glides showed a flux ratio of 1.8 to 3.6 and a level dip of 4 to 27
dB, the same as its plain note changes, so the curve's shape decides alone. Only the sheets that can glide get glides
(`Instrument.can_glide`). Calibrated on a real violin track (8 glides, all checked by eye on its spectrum) and on a
bandoneon, an accordion and a piano track, which cannot glide (0 each), with `scripts/calibrate-glides.py`
(docs/app.md, "Glides").

The glides are attached to the notes (`attach_glides`): the note sounding where the glide starts, at its first pitch,
carries it in `glide` (docs/formats.md), with the curve in cents for the viewers and for the MIDI pitch bend
(`bend_points`). The engine's notes at the pitches the glide passes through (Basic Pitch reads a glissando as a
chromatic run) are dropped: the glide replaces them.

Without Qt or models: numpy only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np

GLIDE_KEY = "glide"
SETTLE_SECONDS = 0.18
PLATEAU_TOLERANCE = 0.35
MIN_PLATEAU_SECONDS = 0.08
# How far the vibrato of a plateau may swing from its semitone.
VIBRATO_REACH = 1.0
EDGE_TOLERANCE = 0.35
MIN_INTERVAL = 1
# The MIDI pitch bend range (notes_io.BEND_RANGE_SEMITONES): a wider glide could not be played back.
MAX_INTERVAL = 12
MIN_SECONDS = 0.1
MAX_SECONDS = 0.6
MAX_BACKTRACK = 0.5
# The part of the move made by frames of at most GRADUAL_STEP semitones must reach MIN_GRADUAL: a jump, even with a
# slow tracker on both sides, is not a glide (the start of a fast shift can be a jump, and the rest must glide).
GRADUAL_STEP = 0.75
MIN_GRADUAL = 1.25
# A slurred scale shows as several jumps with the curve almost still in between: at most MAX_JUMPS frames may move more
# than JUMP_STEP semitones.
JUMP_STEP = 1.0
MAX_JUMPS = 1
# A stop on the way: STOP_FRAMES frames (48 ms) within STOP_MOVE semitones, STOP_MARGIN or more from both ends.
STOP_FRAMES = 4
STOP_MOVE = 0.15
STOP_MARGIN = 0.6
# How far from a glide's ends its notes may start or end (the engines place them within a few of their frames).
ATTACH_TOLERANCE = 0.1


@dataclass(frozen=True)
class Glide:
    """A glide from the pitch `source` to `target` between `start` and `end` (seconds), with the curve every `step`
    seconds from `start` in cents above `source`."""

    start: float
    end: float
    source: int
    target: int
    step: float
    cents: tuple[int, ...]

    def to_dict(self) -> dict:
        return {"start": round(self.start, 4), "end": round(self.end, 4), "from": self.source, "to": self.target,
                "step": round(self.step, 4), "cents": list(self.cents)}

    def path(self) -> tuple[np.ndarray, np.ndarray]:
        """The times and the pitches (MIDI with decimals) of the curve."""
        cents = np.asarray(self.cents, dtype=np.float64)
        return np.round(self.start + np.arange(len(cents)) * self.step, 4), self.source + cents / 100.0


def parse_glide(raw: object) -> Glide | None:
    """A note's `glide` as a Glide; None if it has none or it is not understood (the note still counts)."""
    if not isinstance(raw, dict):
        return None
    try:
        cents = tuple(int(value) for value in raw["cents"])
        glide = Glide(float(raw["start"]), float(raw["end"]), int(raw["from"]), int(raw["to"]), float(raw["step"]),
                      cents)
    except (KeyError, TypeError, ValueError):
        return None
    if glide.end <= glide.start or glide.step <= 0 or len(cents) < 2 or glide.source == glide.target:
        return None
    return glide


def curve_values(curve: dict) -> tuple[float, float, np.ndarray]:
    """(start, step, pitches) of a `pitch_curve`, NaN where it has no pitch."""
    values = np.array([np.nan if value is None else float(value) for value in curve.get("midi", [])],
                      dtype=np.float64)
    return float(curve.get("start", 0.0)), float(curve["step"]), values


def settled_pitch(values: np.ndarray, frames: int) -> np.ndarray:
    """The median of the confident frames over `frames` around each one; NaN where fewer than half have a pitch."""
    count = len(values)
    half = frames // 2
    if count == 0:
        return values.copy()
    padded = np.pad(values, half, constant_values=np.nan)
    windows = np.sort(np.lib.stride_tricks.sliding_window_view(padded, 2 * half + 1), axis=1)
    voiced = np.count_nonzero(np.isfinite(windows), axis=1)
    low = np.clip((voiced - 1) // 2, 0, None)
    high = np.clip(voiced // 2, 0, None)
    rows = np.arange(count)
    median = (windows[rows, low] + windows[rows, high]) / 2
    return np.where((voiced * 2 > 2 * half) & np.isfinite(values), median, np.nan)


@dataclass(frozen=True)
class Plateau:
    """A run of frames held on one semitone: its frames, the semitone and its center (the median of its pitch, which
    is off the semitone when the note is out of tune)."""

    first: int
    last: int
    pitch: int
    center: float


def find_plateaus(values: np.ndarray, step: float) -> list[Plateau]:
    """The runs of frames held on one semitone (vibrato included), at least MIN_PLATEAU_SECONDS long."""
    settled = settled_pitch(values, max(3, round(SETTLE_SECONDS / step)))
    nearest = np.round(settled)
    with np.errstate(invalid="ignore"):
        is_held = ((np.abs(settled - nearest) <= PLATEAU_TOLERANCE)
                   & (np.abs(values - nearest) <= VIBRATO_REACH))
    shortest = max(2, round(MIN_PLATEAU_SECONDS / step))
    plateaus = []
    index, count = 0, len(values)
    while index < count:
        if not is_held[index]:
            index += 1
            continue
        end = index
        while end + 1 < count and is_held[end + 1] and nearest[end + 1] == nearest[index]:
            end += 1
        if end - index + 1 >= shortest:
            plateaus.append(Plateau(index, end, int(nearest[index]), float(np.median(values[index:end + 1]))))
        index = end + 1
    return plateaus


def glide_between(values: np.ndarray, step: float, before: Plateau, after: Plateau) -> tuple[int, int] | None:
    """The first and last frame of the glide from one plateau to the next, None if the passage is not one."""
    if not MIN_INTERVAL <= abs(after.pitch - before.pitch) <= MAX_INTERVAL:
        return None
    settle = max(3, round(SETTLE_SECONDS / step))
    with np.errstate(invalid="ignore"):
        is_arrived = np.abs(values - after.center) <= EDGE_TOLERANCE
        is_leaving = np.abs(values - before.center) <= EDGE_TOLERANCE
    search_from = max(before.first, before.last - settle)
    arrivals = np.flatnonzero(is_arrived[search_from:after.last + 1])
    if not len(arrivals):
        return None
    arrive = search_from + int(arrivals[0])
    departures = np.flatnonzero(is_leaving[before.first:arrive])
    if not len(departures):
        return None
    leave = before.first + int(departures[-1])
    return (leave, arrive) if is_glide_shape(values[leave:arrive + 1], before.center, after.center, step) else None


def is_glide_shape(path: np.ndarray, source: float, target: float, step: float) -> bool:
    """Whether the curve from leaving the pitch `source` to reaching `target` moves like a glide (module
    docstring)."""
    seconds = (len(path) - 1) * step
    if not MIN_SECONDS <= seconds <= MAX_SECONDS or not np.isfinite(path).all():
        return False
    direction = 1.0 if target > source else -1.0
    progress = (path - source) * direction
    if (np.maximum.accumulate(progress) - progress).max() > MAX_BACKTRACK:
        return False
    moves = np.diff(progress)
    is_gradual = np.abs(moves) <= GRADUAL_STEP
    if moves[is_gradual].sum() < MIN_GRADUAL or np.count_nonzero(np.abs(moves) > JUMP_STEP) > MAX_JUMPS:
        return False
    return not has_stop(path, source, target)


def has_stop(path: np.ndarray, source: float, target: float) -> bool:
    """Whether the curve stops on the way (a slurred scale): STOP_FRAMES frames that move at most STOP_MOVE
    semitones, at least STOP_MARGIN away from both ends."""
    if len(path) <= STOP_FRAMES:
        return False
    windows = np.lib.stride_tricks.sliding_window_view(path, STOP_FRAMES)
    is_still = (windows.max(axis=1) - windows.min(axis=1)) <= STOP_MOVE
    middle = windows.mean(axis=1)
    is_away = (np.abs(middle - source) >= STOP_MARGIN) & (np.abs(middle - target) >= STOP_MARGIN)
    return bool((is_still & is_away).any())


def find_glides(curve: dict) -> list[Glide]:
    """The glides of a pitch curve, by shape alone (module docstring), in time order."""
    start, step, values = curve_values(curve)
    if step <= 0 or len(values) < 3:
        return []
    glides = []
    plateaus = find_plateaus(values, step)
    for before, after in pairwise(plateaus):
        if before.pitch == after.pitch:
            continue
        found = glide_between(values, step, before, after)
        if found is None:
            continue
        leave, arrive = found
        cents = tuple(round((value - before.pitch) * 100) for value in values[leave:arrive + 1])
        glides.append(Glide(round(start + leave * step, 4), round(start + arrive * step, 4), before.pitch,
                            after.pitch, step, cents))
    return glides


def detect_glides(curve: dict | None) -> list[Glide]:
    """The glides of a track's pitch curve (None: the track has none)."""
    return [] if curve is None else find_glides(curve)


def attach_glides(notes: list[dict], glides: list[Glide]) -> list[dict]:
    """The notes with each glide in `glide` of the note sounding at its first pitch where it starts, if the glide
    arrives at a note of its second pitch or inside the same note. The notes it passes through are the engine reading
    the slide and are dropped: those between its 2 pitches that start and end inside it, and any other but the one it
    reaches that lies whole within it. The note it leaves lasts until the one it reaches starts, since a glide has no
    silence in it. Sorted by start."""
    ordered = sorted((dict(note) for note in notes), key=lambda note: (note["start"], note["pitch"]))
    dropped: set[int] = set()
    for glide in sorted(glides, key=lambda found: found.start):
        origin = sounding_note(ordered, dropped, glide)
        if origin is None:
            continue
        passed = {index for index, note in enumerate(ordered)
                  if index != origin and index not in dropped and is_passed_note(note, ordered[origin], glide)}
        arrival = arrival_note(ordered, dropped | passed, origin, glide)
        if arrival is None and ordered[origin]["end"] < glide.end - ATTACH_TOLERANCE:
            continue
        ordered[origin][GLIDE_KEY] = glide.to_dict()
        if arrival is not None and ordered[origin]["end"] < ordered[arrival]["start"]:
            ordered[origin]["end"] = ordered[arrival]["start"]
        dropped |= passed
    return [note for index, note in enumerate(ordered) if index not in dropped]


def is_passed_note(note: dict, origin: dict, glide: Glide) -> bool:
    """Whether a note is the engine reading a glide's slide: between its 2 pitches, after the note it leaves and
    ending inside the glide, or of any pitch but the one it reaches and lying whole within the glide."""
    ends_inside = note["end"] <= glide.end + ATTACH_TOLERANCE
    low, high = sorted((glide.source, glide.target))
    if low < note["pitch"] < high and origin["start"] < note["start"] < glide.end and ends_inside:
        return True
    return note["pitch"] != glide.target and note["start"] >= glide.start - ATTACH_TOLERANCE and ends_inside


def sounding_note(notes: list[dict], dropped: set[int], glide: Glide) -> int | None:
    """The latest note of the glide's first pitch that sounds where it starts, without a glide yet."""
    found = None
    for index, note in enumerate(notes):
        if note["start"] > glide.start + ATTACH_TOLERANCE:
            break
        if (index not in dropped and note["pitch"] == glide.source and note["end"] >= glide.start - ATTACH_TOLERANCE
                and GLIDE_KEY not in note):
            found = index
    return found


def arrival_note(notes: list[dict], dropped: set[int], origin: int, glide: Glide) -> int | None:
    """The first note of the glide's second pitch after the one it leaves from, starting before it arrives."""
    for index in range(origin + 1, len(notes)):
        note = notes[index]
        if note["start"] > glide.end + ATTACH_TOLERANCE:
            return None
        if index not in dropped and note["pitch"] == glide.target:
            return index
    return None


def bend_points(notes: list[dict]) -> list[tuple[float, float]]:
    """The pitch bend of a one-line part's glides, in semitones over the note sounding: one point per curve sample of
    each glide, then the bend that holds the glide's last pitch while its note sounds and back to 0 when it ends (or
    right away if the note sounding is at that pitch). In time order."""
    ordered = sorted(notes, key=lambda note: (note["start"], note["pitch"]))
    points: list[tuple[float, float]] = []
    for index, note in enumerate(ordered):
        glide = parse_glide(note.get(GLIDE_KEY))
        if glide is None:
            continue
        arrival = next((later for later in ordered[index + 1:]
                        if later["pitch"] == glide.target and later["start"] <= glide.end + ATTACH_TOLERANCE), None)
        times, pitches = glide.path()
        for time, pitch in zip(times.tolist(), pitches.tolist(), strict=True):
            sounding = arrival if arrival is not None and time >= arrival["start"] else note
            points.append((time, pitch - sounding["pitch"]))
        last = arrival if arrival is not None and glide.end >= arrival["start"] else note
        held = float(glide.target - last["pitch"])
        if held == 0.0:
            points.append((glide.end, 0.0))
        else:
            points.append((glide.end, held))
            points.append((max(float(last["end"]), glide.end), 0.0))
    return sorted(points, key=lambda point: point[0])


@dataclass(frozen=True)
class GlidePaths:
    """The glides of a part's notes as curves to draw or to follow, sorted by start: the span, the note it leaves and
    the one it reaches of each glide, and its points (time and MIDI pitch with decimals) one after another, those of
    glide i from `offsets[i]` to `offsets[i + 1]`."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    sources: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    targets: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    offsets: np.ndarray = field(default_factory=lambda: np.zeros(1, dtype=np.int64))
    times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    pitches: np.ndarray = field(default_factory=lambda: np.zeros(0))

    def __len__(self) -> int:
        return len(self.starts)

    def glide(self, index: int) -> Glide:
        points = slice(int(self.offsets[index]), int(self.offsets[index + 1]))
        cents = np.round((self.pitches[points] - int(self.sources[index])) * 100).astype(int)
        step = float(self.times[points][1] - self.times[points][0])
        return Glide(float(self.starts[index]), float(self.ends[index]), int(self.sources[index]),
                     int(self.targets[index]), step, tuple(cents.tolist()))

    def path(self, index: int) -> tuple[np.ndarray, np.ndarray]:
        points = slice(int(self.offsets[index]), int(self.offsets[index + 1]))
        return self.times[points], self.pitches[points]

    def visible(self, window_start: float, window_end: float) -> list[tuple[np.ndarray, np.ndarray]]:
        """(times, pitches) of the glides that overlap [window_start, window_end]."""
        found = np.flatnonzero((self.starts <= window_end) & (self.ends >= window_start))
        return [self.path(int(index)) for index in found]

    def bend_at(self, seconds: float, note_start: float, note_end: float, pitch: int) -> float:
        """How many semitones (with decimals) a note sounding at `seconds` is bent by a glide under way: the curve
        minus the note it leaves (it starts inside the note) or the one it reaches (it ends inside the note). The
        pitch is matched by pitch class, so an octave moved by the viewer still finds its glide; 0 without one."""
        found = np.flatnonzero((self.starts <= seconds) & (seconds < self.ends))
        for index in found:
            start, end = float(self.starts[index]), float(self.ends[index])
            if note_start - ATTACH_TOLERANCE <= start < note_end and (pitch - int(self.sources[index])) % 12 == 0:
                anchor = int(self.sources[index])
            elif note_start < end <= note_end + ATTACH_TOLERANCE and (pitch - int(self.targets[index])) % 12 == 0:
                anchor = int(self.targets[index])
            else:
                continue
            times, pitches = self.path(int(index))
            return float(np.interp(seconds, times, pitches)) - anchor
        return 0.0

    def follow_notes(self, starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray) -> GlidePaths:
        """The glides moved onto the notes as a viewer shows them (an octave moved into the instrument's range, the
        written pitch of a transposing instrument): each one by what the note it leaves was moved, that note being the
        one sounding where it starts, of its first pitch class if there is one, else the nearest in pitch."""
        moved = []
        shown = np.asarray(pitches, dtype=np.int64)
        for index in range(len(self)):
            glide = self.glide(index)
            sounding = np.flatnonzero((starts - ATTACH_TOLERANCE <= glide.start) & (glide.start < ends))
            same_class = sounding[(shown[sounding] - glide.source) % 12 == 0]
            if len(same_class):
                leaving = int(same_class[0])
            elif len(sounding):
                leaving = int(sounding[np.argmin(np.abs(shown[sounding] - glide.source))])
            else:
                moved.append(glide)
                continue
            shift = int(shown[leaving]) - glide.source
            moved.append(Glide(glide.start, glide.end, glide.source + shift, glide.target + shift, glide.step,
                               glide.cents))
        return build_glide_paths(moved)

    def shifted(self, semitones: int) -> GlidePaths:
        """The same glides moved by a transposition."""
        if not semitones:
            return self
        return GlidePaths(self.starts, self.ends, (self.sources + semitones).astype(np.int16),
                          (self.targets + semitones).astype(np.int16), self.offsets, self.times,
                          self.pitches + semitones)


def build_glide_paths(glides: list[Glide]) -> GlidePaths:
    """GlidePaths of the glides, in any order."""
    glides = sorted((glide for glide in glides if len(glide.cents) >= 2), key=lambda glide: glide.start)
    if not glides:
        return GlidePaths()
    paths = [glide.path() for glide in glides]
    sizes = np.array([len(times) for times, _ in paths], dtype=np.int64)
    return GlidePaths(np.array([glide.start for glide in glides]), np.array([glide.end for glide in glides]),
                      np.array([glide.source for glide in glides], dtype=np.int16),
                      np.array([glide.target for glide in glides], dtype=np.int16),
                      np.concatenate([[0], np.cumsum(sizes)]).astype(np.int64),
                      np.concatenate([times for times, _ in paths]).astype(np.float64),
                      np.concatenate([pitches for _, pitches in paths]).astype(np.float64))


def join_glide_paths(glides: list[GlidePaths]) -> GlidePaths:
    """The glides of several parts in one."""
    return build_glide_paths([paths.glide(index) for paths in glides for index in range(len(paths))])
