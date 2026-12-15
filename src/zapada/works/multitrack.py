"""Multitrack view without interface: which lanes a work has, with which drawing and which chords sound in each stretch.

Lane rules (docs/app.md, "Multitrack view"):

- One lane per instrument with sound, in the order of the Part menu (parts.available_parts).
- The mix of an unseparated work and silent tracks are not lanes.
- With curation of Others, Others is not a lane (its sound is in its units) and neither is a family with child units
  (Winds with Trumpet and Sax): the lanes are the leaves.
- The lanes are grouped as the mixer's tree (`lane_rows`): a family whose children are lanes (Vocals with lead and
  backing vocals, Other with its curated units, Winds with Trumpet and Sax) gets a family lane above them, with its
  whole track's waveform and no notes of its own, and its children go indented under it. A family lane is not a lane
  of `build_lanes` (it does not count to open in multitrack).
- A work with more than 1 lane opens in multitrack; with 1 (or none), or with a solo instrument (parts.solo_part:
  the other lanes only carry what leaked from it), it opens directly in its instrument's viewer.
"""
from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.audio.track_tree import TrackNode, build_track_tree, walk
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.score.harmony import Key, estimate_key, read_chord
from zapada.separation import stems
from zapada.separation.curated_tracks import CuratedTracks, read_current_curated_tracks
from zapada.transcription.track_notes import DRUM_TRACK
from zapada.works.parts import MIX_PART, REASON_SILENT, Part, available_parts
from zapada.works.work import WorkPaths

# How each lane is drawn (docs/app.md): voice with its curve and lyrics, keyboards with the 2 hands, guitar with its
# chords and strums, drums with one row per piece and the rest with a small roll in their range.
DRAWING_VOICE = "voice"
DRAWING_KEYS = "keys"
DRAWING_GUITAR = "guitar"
DRAWING_DRUMS = "drums"
DRAWING_MELODIC = "melodic"
DRAWING_BY_CATALOG_FAMILY = {"voice": DRAWING_VOICE, "keyboard": DRAWING_KEYS, "percussion": DRAWING_DRUMS}
# A plucked string that goes below D2 (the guitar's sixth in Drop D) is a bass: it is drawn as a roll, without chords.
GUITAR_LOWEST_PITCH = 38
# Default range of an instrument with no range in its sheet (the choir voice, the generic roll): C2 to C6.
DEFAULT_RANGE = (36, 84)
# A chord in the chord row needs at least 3 pitch classes sounding at once.
MIN_CHORD_PITCH_CLASSES = 3
# Without bars, the chord row reads each stretch of this length (seconds).
CHORD_FALLBACK_STEP = 0.5


@dataclass(frozen=True)
class Lane:
    """A lane: the track (the same key as the mixer and the Part menu), its curated unit name (empty in the stems.json
    tracks), the sheet it is transcribed with, the drawing, the pitch range, its waveform audio, the state of its
    notes and whether it is the part of a solo instrument."""

    track: str
    name: str
    instrument: str
    drawing: str
    range_low: int
    range_high: int
    audio_file: Path | None
    notes_source: str
    has_notes: bool
    can_transcribe: bool
    is_solo: bool = False


@dataclass(frozen=True)
class ChordSpan:
    """A chord of the global row: from, to and its symbol (`Am7`, `C/G`)."""

    start: float
    end: float
    symbol: str


def instrument_drawing(instrument_id: str) -> str:
    """The lane's drawing according to the sheet's family; an unknown sheet is a roll."""
    try:
        instrument = load_catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return DRAWING_MELODIC
    if instrument.family == "fretted":
        is_guitar = instrument.range_low is not None and instrument.range_low >= GUITAR_LOWEST_PITCH
        return DRAWING_GUITAR if is_guitar else DRAWING_MELODIC
    return DRAWING_BY_CATALOG_FAMILY.get(instrument.family, DRAWING_MELODIC)


def instrument_range(instrument_id: str) -> tuple[int, int]:
    """Pitch range of the sheet; without a sheet or without a range (choir, roll, drums), DEFAULT_RANGE."""
    try:
        instrument = load_catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return DEFAULT_RANGE
    if instrument.range_low is None or instrument.range_high is None:
        return DEFAULT_RANGE
    return instrument.range_low, instrument.range_high


def lane_audio_file(paths: WorkPaths, manifest: stems.StemsManifest, curated: CuratedTracks | None,
                    track: str) -> Path | None:
    """The audio the lane's waveform comes from: the stems.json track or the curated unit's file; None if it is not
    on disk (drums separated into pieces without their whole track)."""
    entry = manifest.entry(track)
    unit = curated.unit(track) if curated is not None else None
    if entry is not None:
        path = paths.stems_dir / entry.file
    elif unit is not None:
        path = paths.stems_dir / unit.file
    else:
        return None
    return path if path.is_file() else None


def _is_lane(part: Part, curated: CuratedTracks | None) -> bool:
    if part.track == MIX_PART or part.reason == REASON_SILENT or part.line:
        return False
    if curated is None or not curated.units:
        return True
    if part.track == stems.OTHERS_STEM:
        return False
    unit = curated.unit(part.track)
    return unit is None or not unit.children


def build_lanes(work_root: Path, parts: Sequence[Part] | None = None) -> list[Lane]:
    """The work's lanes. `parts` avoids rereading the Part menu if it was already read; it raises CodedError if
    stems.json, tracks.json or curation.json are broken (a curation.json of an older format counts as none: the lanes
    are the tracks of stems.json, as in the mixer)."""
    paths = WorkPaths(Path(work_root))
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return []
    parts = available_parts(paths.root) if parts is None else parts
    curated = read_current_curated_tracks(paths.curation_file)
    lanes = []
    for part in parts:
        if not _is_lane(part, curated):
            continue
        low, high = instrument_range(part.instrument)
        drawing = DRAWING_DRUMS if part.track == DRUM_TRACK else instrument_drawing(part.instrument)
        audio_file = lane_audio_file(paths, manifest, curated, part.track)
        lanes.append(Lane(part.track, part.name, part.instrument, drawing, low, high, audio_file, part.notes_source,
                          part.has_notes, part.can_transcribe, part.is_solo))
    return lanes


@dataclass(frozen=True)
class LaneRow:
    """A row of the multitrack in the tree's order: a lane (`node` None) or a family lane above its children (`node`
    is the family, `audio_file` its whole track). `families` are the family lanes it sits under, nearest first."""

    track: str
    families: tuple[str, ...]
    node: TrackNode | None = None
    audio_file: Path | None = None

    @property
    def is_family(self) -> bool:
        return self.node is not None

    @property
    def depth(self) -> int:
        return len(self.families)


def lane_rows(work_root: Path, lanes: Sequence[Lane]) -> list[LaneRow]:
    """The lanes grouped by family, as the mixer's tree (audio.track_tree): each family with at least 1 lane among its
    descendants that is not a lane itself comes first, and its lanes follow indented. A lane outside the tree (an
    unknown track) goes last, at the top level. Raises CodedError if stems.json or curation.json are broken."""
    paths = WorkPaths(Path(work_root))
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    curated = read_current_curated_tracks(paths.curation_file)
    tree = build_track_tree(manifest, frozenset(), curated)
    lane_tracks = {lane.track for lane in lanes}
    families = {node.id for node in walk(tree) if node.id not in lane_tracks and node.children
                and any(track in lane_tracks for track in node.ids()[1:])}
    rows = []
    for node in walk(tree):
        above = tuple(ancestor for ancestor in node.ancestors if ancestor in families)
        if node.id in families:
            rows.append(LaneRow(node.id, above, node, lane_audio_file(paths, manifest, curated, node.id)))
        elif node.id in lane_tracks:
            rows.append(LaneRow(node.id, above))
    listed = {row.track for row in rows}
    rows += [LaneRow(lane.track, ()) for lane in lanes if lane.track not in listed]
    return rows


def is_multitrack(lanes: Sequence[Lane]) -> bool:
    """The work opens in multitrack if it has more than 1 instrument and none of them plays alone."""
    return len(lanes) >= 2 and not any(lane.is_solo for lane in lanes)


def chord_moments(measure_times: Sequence[float], duration: float) -> list[float]:
    """Where the chord row changes stretch: on each downbeat and in the middle of each bar (2 beats in 4/4), or every
    CHORD_FALLBACK_STEP seconds without bars. It includes the end."""
    if len(measure_times) >= 2:
        downbeats = np.asarray(measure_times, dtype=float)
        halves = (downbeats[:-1] + downbeats[1:]) / 2
        moments = np.sort(np.concatenate([downbeats, halves]))
        return [float(moment) for moment in moments if moment < duration] + [duration]
    count = int(np.ceil(duration / CHORD_FALLBACK_STEP))
    return [index * CHORD_FALLBACK_STEP for index in range(count)] + [duration]


def read_chord_spans(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, moments: Sequence[float],
                     key: Key | None) -> list[ChordSpan]:
    """The chord row of the work's pitched notes: in each stretch between 2 moments, the chord of the notes sounding
    at its center, read as the chord panel reads it (harmony.read_chord with the key). Stretches without a chord
    (fewer than 3 pitch classes) stay empty and repeated ones are merged."""
    spans: list[ChordSpan] = []
    for left, right in itertools.pairwise(moments):
        center = (left + right) / 2
        sounding = pitches[(starts <= center) & (ends > center)]
        if len(set(int(pitch) % 12 for pitch in sounding)) < MIN_CHORD_PITCH_CLASSES:
            continue
        reading = read_chord(sorted(int(pitch) for pitch in set(sounding.tolist())), key)
        if reading is None or not reading.symbol:
            continue
        if spans and spans[-1].symbol == reading.symbol and abs(spans[-1].end - left) < 1e-6:
            spans[-1] = ChordSpan(spans[-1].start, right, reading.symbol)
        else:
            spans.append(ChordSpan(left, right, reading.symbol))
    return spans


def estimate_notes_key(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray) -> Key | None:
    """The notes' key, with each one weighing as long as it lasts; None without notes or if it cannot be decided."""
    if len(pitches) == 0:
        return None
    weights = np.bincount(np.asarray(pitches, dtype=int) % 12, weights=np.asarray(ends) - np.asarray(starts),
                          minlength=12)
    estimate = estimate_key(range(12), weights.tolist())
    return None if estimate is None else estimate.key


def read_work_chords(note_sets: Sequence[tuple[np.ndarray, np.ndarray, np.ndarray]], measure_times: Sequence[float],
                     duration: float) -> tuple[list[ChordSpan], Key | None]:
    """The global chord row and the key with the work's harmonic notes (`note_sets`: starts, ends and pitches of each
    piano, guitar, bass and other pitched lane). Without notes, neither of the 2."""
    if not note_sets:
        return [], None
    starts, ends, pitches = (np.concatenate([np.asarray(notes[position]) for notes in note_sets])
                             for position in range(3))
    key = estimate_notes_key(starts, ends, pitches)
    return read_chord_spans(starts, ends, pitches, chord_moments(measure_times, duration), key), key


# Strum: 3 or more notes that start within this window (seconds) form a block.
STRUM_WINDOW = 0.04
MIN_STRUM_NOTES = 3


@dataclass(frozen=True)
class Strums:
    """The strums of a guitar part: start, end, lowest and highest note of each block."""

    starts: np.ndarray
    ends: np.ndarray
    lows: np.ndarray
    highs: np.ndarray

    def __len__(self) -> int:
        return len(self.starts)


def find_strums(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray) -> Strums:
    """Groups the notes that start together (STRUM_WINDOW) and keeps the groups of MIN_STRUM_NOTES or more."""
    starts = np.asarray(starts, dtype=np.float64)
    if len(starts) < MIN_STRUM_NOTES:
        return Strums(np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.int32))
    order = np.argsort(starts, kind="stable")
    sorted_starts = starts[order]
    sorted_ends = np.asarray(ends, dtype=np.float64)[order]
    sorted_pitches = np.asarray(pitches, dtype=np.int32)[order]
    breaks = np.flatnonzero(np.diff(sorted_starts) > STRUM_WINDOW) + 1
    firsts = np.concatenate([[0], breaks]).astype(np.int64)
    kept = np.diff(np.concatenate([firsts, [len(sorted_starts)]])) >= MIN_STRUM_NOTES
    return Strums(sorted_starts[firsts][kept], np.maximum.reduceat(sorted_ends, firsts)[kept],
                  np.minimum.reduceat(sorted_pitches, firsts)[kept], np.maximum.reduceat(sorted_pitches, firsts)[kept])


# Time window of the multitrack: from 5 s to 10 min; 0 is the whole work.
MIN_VIEW_SECONDS = 5.0
MAX_VIEW_SECONDS = 600.0
# Following the playhead, the window jumps when the playhead passes this point and leaves it at the other one.
FOLLOW_EDGE = 0.9
FOLLOW_LEAD = 0.12
# An end of a dragged loop snaps to the bar that is within this (seconds).
SNAP_SECONDS = 0.18


@dataclass
class TimeView:
    """The time window shared by the ruler and the lanes: from where and how many seconds (0, the whole work). Without
    Qt: the widget passes its width."""

    duration: float = 0.0
    start: float = 0.0
    seconds: float = 0.0

    def shown_seconds(self) -> float:
        whole = max(self.duration, MIN_VIEW_SECONDS)
        return whole if self.seconds <= 0 else min(max(self.seconds, MIN_VIEW_SECONDS), whole)

    def set_seconds(self, seconds: float) -> None:
        """How many seconds are seen; what reaches the whole work goes back to 0."""
        whole = max(self.duration, MIN_VIEW_SECONDS)
        seconds = min(max(seconds, MIN_VIEW_SECONDS), MAX_VIEW_SECONDS) if seconds > 0 else 0.0
        self.seconds = 0.0 if seconds <= 0 or seconds >= whole else seconds
        self.start = self.clamp_start(self.start)

    def clamp_start(self, start: float) -> float:
        return min(max(0.0, start), max(0.0, self.duration - self.shown_seconds()))

    def x_of(self, time: float, width: float) -> float:
        return (time - self.start) / self.shown_seconds() * width

    def time_at(self, x: float, width: float) -> float:
        return self.start + x / max(1.0, width) * self.shown_seconds()

    def zoom_at(self, factor: float, x: float, width: float) -> None:
        """Zooms in (factor > 1) or out keeping the time under `x` fixed."""
        anchor = self.time_at(x, width)
        self.set_seconds(self.shown_seconds() / factor)
        self.start = self.clamp_start(anchor - x / max(1.0, width) * self.shown_seconds())

    def scroll(self, seconds: float) -> None:
        self.start = self.clamp_start(self.start + seconds)

    def follow(self, now: float, is_forced: bool = False) -> bool:
        """If the playhead left the window (or passed FOLLOW_EDGE), it shifts it to leave the playhead at FOLLOW_LEAD.
        Returns whether it moved."""
        shown = self.shown_seconds()
        if self.start <= now <= self.start + shown * FOLLOW_EDGE and not is_forced:
            return False
        start = self.clamp_start(now - shown * FOLLOW_LEAD)
        is_moved = abs(start - self.start) > 1e-9
        self.start = start
        return is_moved


def snap_to_measure(time: float, measure_times: np.ndarray) -> float:
    """The nearest bar if it is within SNAP_SECONDS; otherwise, the same time."""
    if not len(measure_times):
        return time
    position = int(np.argmin(np.abs(measure_times - time)))
    nearest = float(measure_times[position])
    return nearest if abs(nearest - time) < SNAP_SECONDS else time
