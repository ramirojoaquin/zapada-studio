"""Export the MIDI of all of a work's parts: a type 1 file with one track per leaf of the track tree that has notes
(each drum piece and each percussion instrument its own, from the drums' notes), named as the tree names it, plus the
tempo track and the markers. The tempo follows the detected beats (`analysis/beats.json`, the beat map the metronome
uses), so every beat of the song falls on a quarter note of the MIDI.
"""
from __future__ import annotations

import json
import statistics
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import mido

from zapada.audio.track_tree import (
    LEAF_FIELD,
    TrackNode,
    is_drum_kit,
    name_of,
    read_leaf_notes,
    read_node_notes,
    read_work_tracks,
    walk,
)
from zapada.errors import CodedError
from zapada.files import atomic_destination
from zapada.score.beat_map import read_work_beat_map
from zapada.separation.stems import read_manifest_or_none
from zapada.transcription.notes_io import (
    DEFAULT_BEATS_PER_MINUTE,
    PERCUSSION_CHANNEL,
    TICKS_PER_BEAT,
    TempoMap,
    build_note_track,
    build_tempo_track,
    read_notes_file,
    seconds_to_ticks,
)
from zapada.transcription.track_notes import DRUM_TRACK, is_derived_track
from zapada.works.markers import read_markers_file
from zapada.works.parts import MIX_PART, Part, available_parts
from zapada.works.work import WorkPaths

MIN_BEATS_PER_MINUTE = 30.0
MAX_BEATS_PER_MINUTE = 300.0
MICROSECONDS_PER_SECOND = 1_000_000
MICROSECONDS_PER_MINUTE = 60 * MICROSECONDS_PER_SECOND


class ExportError(CodedError):
    """An export could not be done (no notes, unreadable file, destination without permission)."""


@dataclass(frozen=True)
class PartNotes:
    """A MIDI track to write: the part (the drums' for a piece or a percussion instrument), its name, its notes in
    seconds and its pedal, and whether it goes on the percussion channel."""

    part: Part
    name: str
    notes: list[dict]
    pedal: list[dict]
    is_drums: bool = False

    @property
    def channel(self) -> int:
        return PERCUSSION_CHANNEL if self.is_drums else 0


def is_chosen(node: TrackNode, tracks: Collection[str] | None) -> bool:
    """The node goes in the file: every one without a choice, otherwise if it or a group that holds it was chosen."""
    return tracks is None or node.id in tracks or any(ancestor in tracks for ancestor in node.ancestors)


def _read_notes(path: Path) -> tuple[list[dict], list[dict]]:
    try:
        return read_notes_file(path)
    except CodedError as error:
        raise ExportError("export-notes-unreadable", str(error), path=str(path)) from error


def collect_part_notes(work_root: Path, part_names: dict[str, str] | None = None,
                       tracks: Collection[str] | None = None) -> list[PartNotes]:
    """The MIDI tracks of the work (only those of `tracks` and their leaves if given), in the tree's order: each leaf
    with notes, a drum piece or a percussion instrument from the drums' notes of its lane, and for the drums the hits
    no leaf holds. Each one is named by `part_names` (the app passes them in the person's language) or by the tree's
    English name. With none, `export-no-notes`."""
    paths = WorkPaths(Path(work_root))
    names = part_names or {}
    parts = {part.track: part for part in available_parts(paths.root)}
    if MIX_PART in parts:
        return _mix_notes(paths, parts[MIX_PART], names)
    tree = read_work_tracks(paths.root).tree
    drums_part = parts.get(DRUM_TRACK)
    collected = []
    for node in walk(tree):
        if not is_chosen(node, tracks):
            continue
        name = names.get(node.id) or name_of(node).english
        if is_derived_track(node.id) and not node.children and drums_part is not None:
            try:
                notes = read_leaf_notes(paths, node.id, is_drum_kit(tree), node.lanes)
            except CodedError as error:
                raise ExportError("export-notes-unreadable", str(error), path=str(paths.midi_dir)) from error
            collected.append(PartNotes(drums_part, name, notes, [], True))
        elif node.id == DRUM_TRACK and node.children and drums_part is not None and drums_part.has_notes:
            rest = [note for note in read_node_notes(paths, node, tree) if note[LEAF_FIELD] == node.id]
            collected.append(PartNotes(drums_part, name, rest, [], True))
        elif not node.children and node.id in parts and parts[node.id].has_notes:
            part = parts[node.id]
            notes, pedal = _read_notes(paths.notes_file(part.notes_source))
            collected.append(PartNotes(part, name, notes, pedal, node.id == DRUM_TRACK))
    collected = [entry for entry in collected if entry.notes]
    if not collected:
        raise ExportError("export-no-notes", path=str(paths.root))
    return collected


def _mix_notes(paths: WorkPaths, part: Part, names: dict[str, str]) -> list[PartNotes]:
    """The only track of a work without separation: the notes its file brought."""
    notes_path = paths.notes_file(part.notes_source)
    if not part.has_notes or not notes_path.is_file():
        raise ExportError("export-no-notes", path=str(paths.root))
    notes, pedal = _read_notes(notes_path)
    if not notes:
        raise ExportError("export-no-notes", path=str(paths.root))
    return [PartNotes(part, names.get(part.track) or part.track, notes, pedal)]


@dataclass(frozen=True)
class MidiTracks:
    """The tracks Export MIDI offers: the work's track tree (the mixer's, each group with its children) and which of
    them have notes to write (a group, if any of its leaves does)."""

    tree: tuple[TrackNode, ...]
    with_notes: frozenset[str]


def midi_tracks(work_root: Path) -> MidiTracks:
    """The tree of Export MIDI. A work that was not separated has a single track, the whole recording."""
    paths = WorkPaths(Path(work_root))
    parts = available_parts(paths.root)
    # A part's notes may live in a source of its own (the piano of the piano-stem transcription), not only in the
    # track's notes file: the parts say which tracks have notes.
    with_notes = frozenset(part.track for part in parts
                           if part.has_notes and paths.notes_file(part.notes_source).is_file())
    if read_manifest_or_none(paths.stems_manifest_file) is None:
        return MidiTracks(tuple(TrackNode(part.track, part.track in with_notes) for part in parts), with_notes)
    tree = read_work_tracks(paths.root, parts_with_notes=with_notes).tree
    # A group has notes through its leaves; only the leaves are tracks of the file.
    return MidiTracks(tree, frozenset(node.id for node in walk(tree) if node.has_notes and not node.children))


def estimate_tempo(work_root: Path, source: str) -> float:
    """Fixed quarter notes per minute for a work without detected beats: the median of the interval between beats of
    `score/<source>.tempo.json` if it exists, otherwise 120."""
    tempo_file = WorkPaths(Path(work_root)).score_dir / f"{source}.tempo.json"
    try:
        beats = json.loads(tempo_file.read_text(encoding="utf-8")).get("beats", [])
    except (OSError, json.JSONDecodeError, AttributeError):
        return DEFAULT_BEATS_PER_MINUTE
    intervals = [later - earlier for earlier, later in pairwise(beats) if later > earlier]
    if not intervals:
        return DEFAULT_BEATS_PER_MINUTE
    bpm = 60.0 / statistics.median(intervals)
    return round(min(max(bpm, MIN_BEATS_PER_MINUTE), MAX_BEATS_PER_MINUTE), 2)


def tempo_map_from_beats(beats: Sequence[float]) -> TempoMap | None:
    """A tempo map that puts each beat on a quarter note: between two beats, the tempo of their interval; before the
    first one, the tempo of the first interval (so the first beat may fall between quarter notes). None with fewer than
    2 increasing beats."""
    times = [float(value) for value in beats]
    if len(times) < 2 or any(later <= earlier for earlier, later in pairwise(times)):
        return None
    # In whole microseconds per quarter note, as the MIDI tempo event stores it: equal intervals give one event.
    tempos = [MICROSECONDS_PER_MINUTE / round((later - earlier) * MICROSECONDS_PER_SECOND)
              for earlier, later in pairwise(times)]
    first_quarter = times[0] * tempos[0] / 60.0
    return TempoMap([(0.0, tempos[0]), *((first_quarter + index, bpm) for index, bpm in enumerate(tempos))])


def read_work_tempo_map(work_root: Path, source: str) -> TempoMap:
    """The work's tempo: its beat map (detected beats with the bars marked by hand); without detected beats, the fixed
    tempo of `estimate_tempo`."""
    paths = WorkPaths(Path(work_root))
    marked = [beat.time for beat in read_markers_file(paths.markers_file).downbeats]
    beat_map = read_work_beat_map(paths.beats_file, paths.structure_file, marked)
    tempo_map = None if beat_map is None else tempo_map_from_beats(beat_map.beats)
    return tempo_map if tempo_map is not None else TempoMap([(0.0, estimate_tempo(work_root, source))])


def read_marker_times(work_root: Path) -> list[tuple[float, str]]:
    """Markers (second, name) of markers.json, sorted; empty if there are none."""
    try:
        document = json.loads(WorkPaths(Path(work_root)).markers_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return sorted((float(entry["time"]), str(entry.get("label", ""))) for entry in document.get("markers", []))


def build_work_midi(work_root: Path, part_names: dict[str, str] | None = None,
                    tracks: Collection[str] | None = None) -> mido.MidiFile:
    parts = collect_part_notes(work_root, part_names, tracks)
    tempo_map = read_work_tempo_map(work_root, parts[0].part.notes_source)
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)
    tempo_track = build_tempo_track(tempo_map)
    tempo_track.insert(0, mido.MetaMessage("track_name", name=WorkPaths(Path(work_root)).root.name, time=0))
    tempo_track.pop()
    previous_tick = 0
    for at_seconds, label in read_marker_times(work_root):
        tick = seconds_to_ticks(at_seconds, tempo_map)
        tempo_track.append(mido.MetaMessage("marker", text=label or "marker", time=max(tick - previous_tick, 0)))
        previous_tick = max(tick, previous_tick)
    tempo_track.append(mido.MetaMessage("end_of_track", time=0))
    midi.tracks.append(tempo_track)
    for entry in parts:
        track = build_note_track(entry.notes, entry.pedal, tempo_map, entry.channel)
        track.insert(0, mido.MetaMessage("track_name", name=entry.name, time=0))
        midi.tracks.append(track)
    return midi


def export_work_midi(work_root: Path, destination: Path, part_names: dict[str, str] | None = None,
                     tracks: Collection[str] | None = None) -> int:
    """Writes the MIDI of the parts (all with notes, or only those of `tracks`) to `destination` (atomic) and returns
    how many part tracks it carries."""
    midi = build_work_midi(work_root, part_names, tracks)
    try:
        with atomic_destination(destination) as temporary:
            midi.save(str(temporary))
    except OSError as error:
        raise ExportError("export-unwritable", str(error), path=str(destination)) from error
    return len(midi.tracks) - 1
