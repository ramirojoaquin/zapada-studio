"""Multitrack view without interface: which lanes a work has, with which drawing and which chords sound in each stretch.

Lane rules (docs/app.md, "Multitrack view"):

- The lanes follow the track tree (`audio.track_tree`): one row per node with sound, in the order of the Part menu. A
  group (Vocals with its lead and backing, a family with its instruments, the drums with its pieces or its percussion
  instruments) is a row above its children, which go indented under it; a leaf (an instrument, a drum piece, a
  percussion instrument) is a row with its own notes.
- The mix of an unseparated work, silent tracks and the lines of a section are not lanes.
- A work with more than 1 lane of its own (the rows that have a part, not the derived ones inside the drums) opens in
  multitrack; with 1 (or none), or with a solo instrument (parts.solo_part: the other lanes only carry what leaked
  from it), it opens directly in its instrument's viewer.
- Drawing by kind (`row_drawing`): voice with its curve; keyboards with hands; drum kit rows; one row per percussion
  instrument for a percussion set (and for the drums when the curation took them for percussion); a group of
  instruments (a family, the voices) shows its children's notes together, each in its child's color; a piece or
  percussion instrument of the drums, its hits in 1 row; everything else, the guitar included, is a melodic roll whose
  pitch range is fitted to the notes present (`fitted_range`).
"""
from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.audio.track_tree import GroupKind, TrackNode, read_work_tracks, walk
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.score.harmony import Key, estimate_key, read_chord
from zapada.separation import stems
from zapada.separation.curated_tracks import CuratedTracks, read_current_curated_tracks
from zapada.separation.grouping import read_grouping_settings
from zapada.transcription.track_notes import DRUM_TRACK, is_derived_track
from zapada.works.parts import MIX_PART, REASON_DERIVED, REASON_GROUP, REASON_SILENT, Part, available_parts
from zapada.works.work import WorkPaths

# How each lane is drawn (docs/app.md): voice with its curve and lyrics, keyboards with the 2 hands, drums with one row
# per piece, percussion with one row per instrument, a group with its children's notes each in its color and the rest
# with a small roll in their range.
DRAWING_VOICE = "voice"
DRAWING_KEYS = "keys"
DRAWING_DRUMS = "drums"
DRAWING_PERCUSSION = "percussion"
DRAWING_GROUP = "group"
DRAWING_MELODIC = "melodic"
DRAWING_BY_CATALOG_FAMILY = {"voice": DRAWING_VOICE, "keyboard": DRAWING_KEYS, "percussion": DRAWING_DRUMS}
# Default range of an instrument with no range in its sheet (the choir voice, the generic roll): C2 to C6.
DEFAULT_RANGE = (36, 84)
# Range of a group, which takes whatever its children play: the whole MIDI scale, fitted to the notes present.
FULL_RANGE = (0, 127)
# A melodic lane shows its notes' range plus this many semitones on each side, and never fewer semitones than the
# minimum (a part of 2 notes is not stretched over the whole lane).
RANGE_MARGIN = 2
MIN_RANGE_SPAN = 12
# A chord in the chord row needs at least 3 pitch classes sounding at once.
MIN_CHORD_PITCH_CLASSES = 3
# Without bars, the chord row reads each stretch of this length (seconds).
CHORD_FALLBACK_STEP = 0.5


@dataclass(frozen=True)
class Lane:
    """A lane with a part of its own: the track (the same key as the mixer and the Part menu), its curated unit name
    (empty in the stems.json tracks), the sheet it is transcribed with, the drawing, the pitch range, its waveform
    audio, the state of its notes, whether it is the part of a solo instrument and its node of the track tree."""

    track: str
    name: str
    instrument: str | None
    drawing: str
    range_low: int
    range_high: int
    audio_file: Path | None
    notes_source: str
    has_notes: bool
    can_transcribe: bool
    is_solo: bool = False
    node: TrackNode | None = None


@dataclass(frozen=True)
class ChordSpan:
    """A chord of the global row: from, to and its symbol (`Am7`, `C/G`)."""

    start: float
    end: float
    symbol: str


def instrument_drawing(instrument_id: str | None) -> str:
    """The lane's drawing according to the sheet's family; an unknown sheet is a roll (the guitar and the other
    fretted instruments too)."""
    if instrument_id is None:
        return DRAWING_MELODIC
    try:
        instrument = load_catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return DRAWING_MELODIC
    return DRAWING_BY_CATALOG_FAMILY.get(instrument.family, DRAWING_MELODIC)


def instrument_range(instrument_id: str | None) -> tuple[int, int]:
    """Pitch range of the sheet; without a sheet or without a range (choir, roll, drums), DEFAULT_RANGE."""
    if instrument_id is None:
        return DEFAULT_RANGE
    try:
        instrument = load_catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return DEFAULT_RANGE
    if instrument.range_low is None or instrument.range_high is None:
        return DEFAULT_RANGE
    return instrument.range_low, instrument.range_high


def fitted_range(base: tuple[int, int], pitches: np.ndarray) -> tuple[int, int]:
    """The pitch range a melodic lane shows: `base` (the instrument's range) clipped to the notes present plus
    RANGE_MARGIN semitones, so a dense part is readable; notes outside `base` widen it to reach them, and it never
    spans fewer than MIN_RANGE_SPAN semitones. Without notes, `base`."""
    if not len(pitches):
        return base
    lowest, highest = int(np.min(pitches)) - RANGE_MARGIN, int(np.max(pitches)) + RANGE_MARGIN
    low, high = max(base[0], lowest), min(base[1], highest)
    if low > high:
        low, high = lowest, highest
    missing = MIN_RANGE_SPAN - (high - low)
    if missing > 0:
        low, high = low - missing // 2, high + missing - missing // 2
        if low < FULL_RANGE[0]:
            low, high = FULL_RANGE[0], FULL_RANGE[0] + MIN_RANGE_SPAN
        elif high > FULL_RANGE[1]:
            low, high = FULL_RANGE[1] - MIN_RANGE_SPAN, FULL_RANGE[1]
    return low, high


def row_drawing(node: TrackNode, instrument: str | None) -> str:
    """How the lane of a tree node is drawn: by what the drums are (a percussion set, a percussion verdict, a kit),
    by being a piece or percussion instrument derived from the drums (its hits in 1 row), by being a group of
    instruments, and otherwise by its sheet."""
    if node.group_kind == GroupKind.PERCUSSION_SET or is_derived_track(node.id) \
            or (node.id == DRUM_TRACK and node.is_percussion):
        return DRAWING_PERCUSSION
    if node.group_kind == GroupKind.DRUM_KIT or node.id == DRUM_TRACK:
        return DRAWING_DRUMS
    if node.is_group and node.group_kind != GroupKind.SECTION:
        return DRAWING_GROUP
    return instrument_drawing(instrument)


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
    """A part with a lane of its own: groups and derived leaves (in the Part menu with `with_groups`) are rows of the
    tree (`lane_rows`), not lanes."""
    if part.track == MIX_PART or part.reason in (REASON_SILENT, REASON_GROUP, REASON_DERIVED) or part.line:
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
    curated = read_current_curated_tracks(paths.curation_file, read_grouping_settings())
    lanes = []
    for part in parts:
        if not _is_lane(part, curated):
            continue
        low, high = instrument_range(part.instrument)
        drawing = row_drawing(part.node, part.instrument) if part.node is not None \
            else instrument_drawing(part.instrument)
        audio_file = lane_audio_file(paths, manifest, curated, part.track)
        lanes.append(Lane(part.track, part.name, part.instrument, drawing, low, high, audio_file, part.notes_source,
                          part.has_notes, part.can_transcribe, part.is_solo, part.node))
    return lanes


@dataclass(frozen=True)
class LaneRow:
    """A row of the multitrack in the tree's order, for any node with sound: a lane of its own (`lane`), a group above
    its children (`children` are the tracks of the rows under it) or a piece or percussion instrument derived from
    the drums (neither). `families` are the group rows it sits under, nearest first; `audio_file` is its waveform
    (None for a derived node, whose sound is inside its parent's file)."""

    track: str
    families: tuple[str, ...]
    node: TrackNode
    drawing: str
    range_low: int
    range_high: int
    audio_file: Path | None = None
    lane: Lane | None = None
    children: tuple[str, ...] = ()

    @property
    def is_group(self) -> bool:
        """It has rows under it (a caret folds them)."""
        return bool(self.children)

    @property
    def is_family(self) -> bool:
        """No part of its own (Vocals, a family, a drum piece, a percussion instrument): not played alone, not
        transcribed from its lane."""
        return self.lane is None

    @property
    def is_derived(self) -> bool:
        """A drum piece or a percussion instrument: its notes are the drums' of its lane."""
        return is_derived_track(self.track)

    @property
    def depth(self) -> int:
        return len(self.families)


def _has_row(node: TrackNode, lane_tracks: set[str], has_lane_above: bool) -> bool:
    """A node has a row if it is a lane, if it is derived from a drums lane, or if it is a group with a row under it;
    the lines of a section never do."""
    if node.line:
        return False
    if node.id in lane_tracks:
        return True
    if is_derived_track(node.id):
        return has_lane_above
    return any(_has_row(child, lane_tracks, has_lane_above) for child in node.children)


def lane_rows(work_root: Path, lanes: Sequence[Lane]) -> list[LaneRow]:
    """The rows of the multitrack as the mixer's tree (audio.track_tree): each node that is a lane, each group with a
    row under it (before its children, which go indented) and each piece or percussion instrument of a drums lane. A
    lane outside the tree (an unknown track) goes last, at the top level. Raises CodedError if stems.json or
    curation.json are broken."""
    paths = WorkPaths(Path(work_root))
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    work_tracks = read_work_tracks(paths.root)
    tree, curated = work_tracks.tree, work_tracks.curated
    by_track = {lane.track: lane for lane in lanes}
    lane_tracks = set(by_track)
    shown = {node.id for node in walk(tree)
             if _has_row(node, lane_tracks, any(ancestor in lane_tracks for ancestor in node.ancestors))}
    rows = []
    for node in walk(tree):
        if node.id not in shown:
            continue
        lane = by_track.get(node.id)
        families = tuple(ancestor for ancestor in node.ancestors if ancestor in shown)
        children = tuple(child.id for child in node.children if child.id in shown)
        if lane is not None:
            rows.append(LaneRow(node.id, families, node, lane.drawing, lane.range_low, lane.range_high,
                                lane.audio_file, lane, children))
            continue
        drawing = row_drawing(node, None)
        low, high = FULL_RANGE if drawing == DRAWING_GROUP else DEFAULT_RANGE
        audio_file = None if node.is_shared else lane_audio_file(paths, manifest, curated, node.id)
        rows.append(LaneRow(node.id, families, node, drawing, low, high, audio_file, None, children))
    listed = {row.track for row in rows}
    rows += [LaneRow(lane.track, (), lane.node or TrackNode(lane.track), lane.drawing, lane.range_low, lane.range_high,
                     lane.audio_file, lane) for lane in lanes if lane.track not in listed]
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
