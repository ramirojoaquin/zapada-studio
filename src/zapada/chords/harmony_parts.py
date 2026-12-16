"""The transcribed parts of a work as evidence for the chords: which parts carry the harmony and with what role.

Each part of the Part menu (`zapada.works.parts`) with notes gets a role by what it is, never by its name:

- the drums and the percussion are left out;
- the bass instruments (the `bass` track, a bass guitar, a double bass, a tuba) give the bass line;
- the lead vocals and every single-line instrument that is not a section (a saxophone solo, a flute, a violin) carry
  the melody: their notes weigh little, so a passing melody note does not change the chord;
- the rest accompany: keyboards, guitars, the piano, choirs and backing vocals, pads, and the sections of strings,
  brass or woodwinds split into lines (they play chords).

The `prior` of a part is how much its engine is trusted on chords (Transkun reads polyphony best, Basic Pitch adds
harmonics); the analysis also weighs each part by how well it matches the audio (`evidence.part_reliability`).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.chords.evidence import PartNotes, PartRole
from zapada.errors import CodedError
from zapada.transcription.notes_io import read_notes_file
from zapada.transcription.track_notes import (
    BASIC_PITCH,
    BASS_INSTRUMENTS,
    DRUM_TRACK,
    HITS_MODES,
    MONOPHONIC,
    SWIFT_F0,
    TRANSKUN,
    YOURMT3,
    read_current_tracks_manifest,
)
from zapada.works.parts import MIX_PART, available_parts, sounding_parts
from zapada.works.work import PIANO_STEM_SOURCE, WorkPaths

LOGGER = logging.getLogger(__name__)

LEAD_TRACKS = frozenset({"lead_vocals", "vocals"})
BASS_TRACK = "bass"
LOW_INSTRUMENTS = BASS_INSTRUMENTS | {"double-bass", "tuba", "contrabassoon"}
PERCUSSION_INSTRUMENTS = frozenset({"drum-kit", "percussion"})
# Trust in each engine's notes for reading chords, before comparing them with the audio.
ENGINE_PRIORS = {TRANSKUN: 1.0, YOURMT3: 0.9, SWIFT_F0: 0.85, BASIC_PITCH: 0.75}
UNKNOWN_ENGINE_PRIOR = 0.7
# A section with at least this many lines plays chords (docs/formats.md, "Lines of a section").
CHORD_SECTION_LINES = 2


def part_role(track: str, instrument: str | None, mode: str | None, lines: int) -> PartRole | None:
    """The role of a part in the harmony, or None if it has none (drums and percussion)."""
    if track == DRUM_TRACK or mode in HITS_MODES or instrument in PERCUSSION_INSTRUMENTS:
        return None
    if track in LEAD_TRACKS:
        return PartRole.MELODY
    if track == BASS_TRACK or instrument in LOW_INSTRUMENTS:
        return PartRole.BASS
    if mode == MONOPHONIC and lines < CHORD_SECTION_LINES:
        return PartRole.MELODY
    return PartRole.ACCOMPANIMENT


def notes_arrays(notes: list[dict]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    pitches = np.array([int(note["pitch"]) for note in notes], dtype=int)
    starts = np.array([float(note["start"]) for note in notes], dtype=float)
    ends = np.array([max(float(note["end"]), float(note["start"])) for note in notes], dtype=float)
    velocities = np.array([80 if note.get("velocity") is None else int(note["velocity"]) for note in notes],
                          dtype=float)
    return pitches, starts, ends, velocities


@dataclass(frozen=True)
class HarmonyPart:
    """A part of the work with a role in the harmony: its notes source, role and engine."""

    track: str
    notes_source: str
    role: PartRole
    engine: str | None


def harmony_parts(paths: WorkPaths) -> list[HarmonyPart]:
    """The parts of the work with a role in the harmony, whether or not they have notes yet; none if the work has no
    separated tracks. A broken tracks.json or curation.json is logged and gives none: the chords use the audio."""
    try:
        parts = sounding_parts(available_parts(paths.root))
        manifest = read_current_tracks_manifest(paths)["tracks"]
    except CodedError as error:
        LOGGER.warning("The parts of %s cannot be read, the chords use the audio alone: %s", paths.root, error)
        return []
    found = []
    for part in parts:
        if part.track == MIX_PART:
            continue
        entry = manifest.get(part.track, {})
        role = part_role(part.track, part.instrument, entry.get("mode"), int(entry.get("lines") or 1))
        if role is not None:
            engine = TRANSKUN if part.notes_source == PIANO_STEM_SOURCE else entry.get("engine")
            found.append(HarmonyPart(part.track, part.notes_source, role, engine))
    return found


def read_part_notes(paths: WorkPaths) -> list[PartNotes]:
    """The notes of the parts with a role in the harmony, with their prior. A part whose notes are missing or cannot
    be read is left out (logged if they cannot be read): the chords are read without it."""
    found: list[PartNotes] = []
    for part in harmony_parts(paths):
        notes_file = paths.notes_file(part.notes_source)
        if not notes_file.is_file():
            continue
        try:
            notes, _ = read_notes_file(notes_file)
        except CodedError as error:
            LOGGER.warning("Notes of %s left out of the chords: %s", notes_file, error)
            continue
        found.append(PartNotes(part.track, part.role, *notes_arrays(notes),
                               prior=ENGINE_PRIORS.get(part.engine, UNKNOWN_ENGINE_PRIOR)))
    return found


def notes_input_files(paths: WorkPaths) -> list[Path]:
    """The notes files the chords read (those of the parts with a role in the harmony), for the step's inputs."""
    return [paths.notes_file(part.notes_source) for part in harmony_parts(paths)]
