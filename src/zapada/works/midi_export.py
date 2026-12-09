"""Exportar el MIDI de todas las partes de una obra (COMP-20): un archivo tipo 1 con una pista por parte que tiene
notas, más la pista de tempo y los marcadores.

También es la fuente de las partes con notas, el tempo y los marcadores que usa la exportación a DAWproject.
"""
from __future__ import annotations

import json
import os
import statistics
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import mido

from zapada.errors import CodedError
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
from zapada.works.parts import Part, available_parts
from zapada.works.work import WorkPaths

MIN_BEATS_PER_MINUTE = 30.0
MAX_BEATS_PER_MINUTE = 300.0


class ExportError(CodedError):
    """Una exportación no se pudo hacer (sin notas, archivo ilegible, destino sin permiso)."""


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


def collect_part_notes(work_root: Path) -> list[PartNotes]:
    """Las partes de la obra que tienen notas, con sus notas en segundos. Sin ninguna, `export-no-notes`."""
    paths = WorkPaths(Path(work_root))
    collected = []
    for part in available_parts(paths.root):
        notes_path = paths.notes_file(part.notes_source)
        if not part.has_notes or not notes_path.is_file():
            continue
        try:
            notes, pedal = read_notes_file(notes_path)
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise ExportError("export-notes-unreadable", str(error), path=str(notes_path)) from error
        if notes:
            collected.append(PartNotes(part, part.name or part.track, notes, pedal))
    if not collected:
        raise ExportError("export-no-notes", path=str(paths.root))
    return collected


def estimate_tempo(work_root: Path, source: str) -> float:
    """Negras por minuto de la obra: la mediana del intervalo entre pulsos de `score/<fuente>.tempo.json` si existe, si
    no 120."""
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


def read_marker_times(work_root: Path) -> list[tuple[float, str]]:
    """Marcadores (segundo, nombre) de markers.json, ordenados; vacío si no hay."""
    try:
        document = json.loads(WorkPaths(Path(work_root)).markers_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return sorted((float(entry["time"]), str(entry.get("label", ""))) for entry in document.get("markers", []))


def build_work_midi(work_root: Path) -> mido.MidiFile:
    parts = collect_part_notes(work_root)
    bpm = estimate_tempo(work_root, parts[0].part.notes_source)
    tempo_map = TempoMap([(0.0, bpm)])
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


def export_work_midi(work_root: Path, destination: Path) -> int:
    """Escribe el MIDI de todas las partes en `destination` (atómico) y devuelve cuántas pistas de partes lleva."""
    midi = build_work_midi(work_root)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        midi.save(str(temporary))
        os.replace(temporary, destination)
    except OSError as error:
        raise ExportError("export-unwritable", str(error), path=str(destination)) from error
    return len(midi.tracks) - 1
