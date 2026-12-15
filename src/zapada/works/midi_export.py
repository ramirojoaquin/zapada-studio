"""Export the MIDI of all of a work's parts: a type 1 file with one track per part that has notes, plus the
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

from zapada.audio.track_tree import TrackNode, build_track_tree
from zapada.errors import CodedError
from zapada.files import atomic_destination
from zapada.score.beat_map import read_work_beat_map
from zapada.separation.curated_tracks import read_current_curated_tracks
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
from zapada.transcription.track_notes import DRUM_TRACK
from zapada.works.markers import read_markers_file
from zapada.works.parts import Part, available_parts
from zapada.works.work import WorkPaths

MIN_BEATS_PER_MINUTE = 30.0
MAX_BEATS_PER_MINUTE = 300.0
MICROSECONDS_PER_SECOND = 1_000_000
MICROSECONDS_PER_MINUTE = 60 * MICROSECONDS_PER_SECOND


class ExportError(CodedError):
    """An export could not be done (no notes, unreadable file, destination without permission)."""


@dataclass(frozen=True)
class PartNotes:
    part: Part
    name: str
    notes: list[dict]
    pedal: list[dict]

    @property
    def is_drums(self) -> bool:
        return self.part.track == DRUM_TRACK

    @property
    def channel(self) -> int:
        return PERCUSSION_CHANNEL if self.is_drums else 0


def collect_part_notes(work_root: Path, part_names: dict[str, str] | None = None,
                       tracks: Collection[str] | None = None) -> list[PartNotes]:
    """The work's parts that have notes (only those of `tracks` if given), with their notes in seconds and their name
    (the one of `part_names`, which the app passes in the person's language; otherwise the curated unit's or the track
    id). With none, `export-no-notes`."""
    paths = WorkPaths(Path(work_root))
    collected = []
    for part in available_parts(paths.root):
        notes_path = paths.notes_file(part.notes_source)
        if not part.has_notes or not notes_path.is_file() or (tracks is not None and part.track not in tracks):
            continue
        try:
            notes, pedal = read_notes_file(notes_path)
        except CodedError as error:
            raise ExportError("export-notes-unreadable", str(error), path=str(notes_path)) from error
        if notes:
            name = (part_names or {}).get(part.track) or part.name or part.track
            collected.append(PartNotes(part, name, notes, pedal))
    if not collected:
        raise ExportError("export-no-notes", path=str(paths.root))
    return collected


@dataclass(frozen=True)
class MidiTracks:
    """The tracks Export MIDI offers: the work's track tree (the mixer's, each family with its children) and which of
    them are parts with notes, the only ones that go in the file."""

    tree: tuple[TrackNode, ...]
    with_notes: frozenset[str]


def midi_tracks(work_root: Path) -> MidiTracks:
    """The tree of Export MIDI. A work that was not separated has a single track, the whole recording."""
    paths = WorkPaths(Path(work_root))
    parts = available_parts(paths.root)
    with_notes = frozenset(part.track for part in parts
                           if part.has_notes and paths.notes_file(part.notes_source).is_file())
    manifest = read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return MidiTracks(tuple(TrackNode(part.track, part.track in with_notes) for part in parts), with_notes)
    lines = {part.track: part.section for part in parts if part.line}
    tree = build_track_tree(manifest, with_notes, read_current_curated_tracks(paths.curation_file), lines)
    return MidiTracks(tree, with_notes)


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
