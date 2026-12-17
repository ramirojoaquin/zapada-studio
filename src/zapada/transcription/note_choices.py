"""Sensitivity and engine chosen per track: each engine's candidates with their presence score and the rewriting of the
active notes from them (docs/formats.md, "Candidates per engine").

The presence threshold (zapada.transcription.note_presence) scores each note instead of discarding it; here everything
the engine gave is saved and which notes are seen is chosen with a sensitivity, without transcribing again. Light on
purpose (without audio or models): the transcribe-track stage and the app use it, which moves the slider live.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_text_atomically
from zapada.formats import CANDIDATES_VERSION, check_format
from zapada.transcription.glides import Glide, attach_glides, parse_glide
from zapada.transcription.notes_io import pieces_of
from zapada.transcription.track_notes import (
    MONOPHONIC,
    candidates_file,
    read_tracks_manifest,
    record_track,
    track_midi_file,
    track_notes_file,
    write_track_midi,
    write_track_notes,
)
from zapada.works.work import WorkPaths, relative_work_path, resolve_work_path

# Threshold strictness levels: from much more permissive to much stricter; 0 is the measured cut. A note that
# does not pass even at the most permissive has DISCARDED_LEVEL. Sensitivity is the level with the sign changed.
MIN_LEVEL = -10
MAX_LEVEL = 10
DISCARDED_LEVEL = MIN_LEVEL - 1
DEFAULT_SENSITIVITY = 0
# A single voice: two notes that start within 30 ms are the same (the stronger stays); a note that starts cuts the
# previous one, unless it falls entirely inside and has less than half its intensity (a harmonic).
SIMULTANEOUS_SECONDS = 0.03
OVERTONE_VELOCITY_RATIO = 0.5
MIN_NOTE_SECONDS = 0.05
NOTE_FIELDS = ("pitch", "start", "end", "velocity", "hand")


@dataclass(frozen=True)
class PresenceScores:
    """The highest level at which a note passes each threshold test: active spans, bleed, noise and the engine's own
    thresholds (zapada.transcription.engine_levels: MAX_LEVEL for a note of its usual thresholds, negative for one
    only its permissive pass gives)."""

    silent: int
    bleed: int
    noise: int
    engine: int = MAX_LEVEL

    def failed_check(self, strictness: int) -> str | None:
        """The first test the note does not pass at that level (in the presence threshold's order, the engine's
        last), or None if it passes all 4."""
        for check, level in (("silent", self.silent), ("bleed", self.bleed), ("noise", self.noise),
                             ("engine", self.engine)):
            if level < strictness:
                return check
        return None

    def to_list(self) -> list[int]:
        return [self.silent, self.bleed, self.noise, self.engine]


@dataclass(frozen=True)
class NoteCandidates:
    """Everything an engine gave for a track: the notes seen at some sensitivity (with their score in `presence`), the
    scores of the rest and what its entry in tracks.json says."""

    source: str
    engine: str
    engine_version: str
    instrument: str
    mode: str
    dropped_out_of_range: int
    seconds: float
    created: str
    notes: list[dict]
    discarded: list[PresenceScores]
    pitch_curve: dict | None = None
    # The glides of the track's pitch curve (zapada.transcription.glides), attached to the notes seen.
    glides: tuple[Glide, ...] = ()


@dataclass(frozen=True)
class NoteChoice:
    """The notes seen at a sensitivity and how many are not, per test."""

    notes: list[dict]
    dropped_silent: int
    dropped_bleed: int
    dropped_noise: int
    dropped_engine: int = 0


def clamp_sensitivity(value: object) -> int:
    """A valid sensitivity: an integer between -10 and 10; anything else is the default."""
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_SENSITIVITY
    return max(MIN_LEVEL, min(MAX_LEVEL, value))


def note_fields(note: dict) -> dict:
    """The fields of a note that the candidates and the active notes keep: NOTE_FIELDS and `pieces` when it was joined
    from 2 or more engine notes (zapada.transcription.held_notes)."""
    fields = {key: note.get(key) for key in NOTE_FIELDS}
    if pieces_of(note) > 1:
        fields["pieces"] = pieces_of(note)
    return fields


def scores_of(note: dict) -> PresenceScores:
    return PresenceScores(*note["presence"])


def split_candidates(notes: list[dict], scores: list[PresenceScores]) -> tuple[list[dict], list[PresenceScores]]:
    """The notes seen at some sensitivity, with their score inside, and the scores of those that are not."""
    kept, discarded = [], []
    for note, score in zip(notes, scores, strict=True):
        if score.failed_check(MIN_LEVEL) is None:
            kept.append({**note_fields(note), "presence": score.to_list()})
        else:
            discarded.append(score)
    return kept, discarded


def reduce_to_one_voice(notes: list[dict]) -> list[dict]:
    """One note at a time (see SIMULTANEOUS_SECONDS and OVERTONE_VELOCITY_RATIO); those that end up very short go
    away."""
    kept: list[dict] = []
    for note in sorted(notes, key=lambda note: (note["start"], -note["velocity"])):
        if kept:
            previous = kept[-1]
            if note["start"] - previous["start"] < SIMULTANEOUS_SECONDS:
                if note["velocity"] > previous["velocity"]:
                    kept[-1] = note
                continue
            if note["start"] < previous["end"]:
                is_overtone = (note["end"] <= previous["end"]
                               and note["velocity"] < OVERTONE_VELOCITY_RATIO * previous["velocity"])
                if is_overtone:
                    continue
                kept[-1] = {**previous, "end": note["start"]}
        kept.append(note)
    return [note for note in kept if note["end"] - note["start"] >= MIN_NOTE_SECONDS]


def choose_notes(candidates: NoteCandidates, sensitivity: int) -> NoteChoice:
    """The notes that pass the threshold with that sensitivity (and a single voice in the monophonic ones, afterwards,
    with the track's glides attached) and those that do not."""
    strictness = -clamp_sensitivity(sensitivity)
    counts = {"silent": 0, "bleed": 0, "noise": 0, "engine": 0}
    kept = []
    for note in candidates.notes:
        reason = scores_of(note).failed_check(strictness)
        if reason is None:
            kept.append(note_fields(note))
        else:
            counts[reason] += 1
    for score in candidates.discarded:
        counts[score.failed_check(strictness)] += 1
    notes = reduce_to_one_voice(kept) if candidates.mode == MONOPHONIC else kept
    if candidates.glides:
        notes = attach_glides(notes, list(candidates.glides))
    return NoteChoice(notes, counts["silent"], counts["bleed"], counts["noise"], counts["engine"])


def write_candidates(path: Path, candidates: NoteCandidates) -> None:
    """The notes go in the engine's order and unrounded: so sensitivity 0 gives exactly
    the presence threshold's notes."""
    payload = {"version": CANDIDATES_VERSION, "source": candidates.source, "engine": candidates.engine,
               "engine_version": candidates.engine_version, "instrument": candidates.instrument,
               "mode": candidates.mode, "dropped_out_of_range": candidates.dropped_out_of_range,
               "seconds": candidates.seconds, "created": candidates.created, "notes": candidates.notes,
               "discarded": [score.to_list() for score in candidates.discarded]}
    if candidates.pitch_curve is not None:
        payload["pitch_curve"] = candidates.pitch_curve
    if candidates.glides:
        payload["glides"] = [glide.to_dict() for glide in candidates.glides]
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def is_valid_scores(value: object) -> bool:
    """3 scores (candidates written before the engine test, which then passes at every level) or 4."""
    return (isinstance(value, list) and len(value) in (3, 4)
            and all(isinstance(level, int) and DISCARDED_LEVEL <= level <= MAX_LEVEL for level in value))


def read_candidates(path: Path) -> NoteCandidates:
    """An engine's candidates; CodedError `note-candidates-unreadable` if they are missing or not understood."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CodedError("note-candidates-unreadable", str(error), path=str(path)) from error
    check_format(payload, CANDIDATES_VERSION, path)
    try:
        notes = payload["notes"]
        discarded = payload["discarded"]
        if not all(isinstance(note, dict) and is_valid_scores(note.get("presence"))
                   and all(key in note for key in NOTE_FIELDS) for note in notes):
            raise ValueError("a note without its fields or its score")
        if not all(is_valid_scores(score) for score in discarded):
            raise ValueError("an invalid discarded score")
        return NoteCandidates(str(payload["source"]), str(payload["engine"]), str(payload.get("engine_version", "")),
                              str(payload["instrument"]), str(payload["mode"]),
                              int(payload.get("dropped_out_of_range", 0)), float(payload.get("seconds", 0.0)),
                              str(payload.get("created", "")), notes,
                              [PresenceScores(*score) for score in discarded], payload.get("pitch_curve"),
                              read_glides(payload.get("glides", [])))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise CodedError("note-candidates-unreadable", str(error), path=str(path)) from error


def read_glides(raw: object) -> tuple[Glide, ...]:
    """The `glides` of a candidates file; ValueError if it is not a list of glides."""
    if not isinstance(raw, list):
        raise ValueError("glides is not a list")
    glides = tuple(parse_glide(entry) for entry in raw)
    if any(glide is None for glide in glides):
        raise ValueError("an invalid glide")
    return glides


def candidate_record(paths: WorkPaths, path: Path, candidates: NoteCandidates) -> dict:
    """An engine's record in `candidates` of tracks.json."""
    return {"file": relative_work_path(paths.root, path), "engine_version": candidates.engine_version,
            "seconds": candidates.seconds, "created": candidates.created}


def write_note_choice(paths: WorkPaths, track: str, candidates: NoteCandidates, sensitivity: int) -> NoteChoice:
    """Rewrites the track's active notes (notes.json and .mid) with what is seen at that sensitivity."""
    choice = choose_notes(candidates, sensitivity)
    write_track_notes(track_notes_file(paths, track), candidates.source, choice.notes, candidates.pitch_curve)
    write_track_midi(track_midi_file(paths, track), choice.notes, candidates.mode)
    return choice


def chosen_fields(candidates: NoteCandidates, choice: NoteChoice, sensitivity: int) -> dict:
    """The tracks.json fields that depend on the active engine (with its mode: a section with SwiftF0 goes with a single
    voice) and on the sensitivity."""
    return {"engine": candidates.engine, "engine_version": candidates.engine_version, "mode": candidates.mode,
            "notes": len(choice.notes), "dropped_out_of_range": candidates.dropped_out_of_range,
            "dropped_silent": choice.dropped_silent, "dropped_bleed": choice.dropped_bleed,
            "dropped_noise": choice.dropped_noise, "dropped_engine": choice.dropped_engine,
            "sensitivity": clamp_sensitivity(sensitivity)}


def has_candidates(entry: dict | None) -> bool:
    """Whether a tracks.json entry can be adjusted: it has candidates. An entry without a `candidates` object (the
    drums and the lines of a split section) cannot."""
    return isinstance(entry, dict) and isinstance(entry.get("candidates"), dict) and bool(entry["candidates"])


def read_track_candidates(paths: WorkPaths, track: str, engine: str) -> NoteCandidates:
    """The candidates of an already transcribed engine of the track, according to its record in tracks.json."""
    entry = read_tracks_manifest(paths)["tracks"].get(track)
    record = entry["candidates"].get(engine) if has_candidates(entry) else None
    if not isinstance(record, dict) or not isinstance(record.get("file"), str):
        raise CodedError("note-candidates-unreadable", f"no candidates from {engine}",
                         path=str(candidates_file(paths, track, engine)))
    return read_candidates(resolve_work_path(paths.root, record["file"]))


def apply_note_choice(paths: WorkPaths, track: str, engine: str, sensitivity: int,
                      engine_choice: str | None = None) -> dict:
    """Leaves an already transcribed engine active with a sensitivity: rewrites the track's notes and its entry in
    tracks.json, without models. `engine_choice` (track_notes.ENGINE_CHOICES) records who chose the engine; None keeps
    the entry's. Returns the new entry."""
    candidates = read_track_candidates(paths, track, engine)
    choice = write_note_choice(paths, track, candidates, sensitivity)
    entry = read_tracks_manifest(paths)["tracks"][track]
    updated = {**entry, **chosen_fields(candidates, choice, sensitivity),
               **({"engine_choice": engine_choice} if engine_choice is not None else {})}
    record_track(paths, track, updated)
    return updated
