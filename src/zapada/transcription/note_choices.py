"""Sensibilidad y motor elegidos por pista: los candidatos de cada motor con su puntaje de presencia y la
reescritura de las notas activas desde ellos (docs/formats.md, "Candidatos por motor").

El umbral de presencia (zapada.transcription.note_presence) puntúa cada nota en vez de descartarla; acá se guarda todo
lo que dio el motor y se elige qué notas se ven con una sensibilidad, sin volver a transcribir. Liviano a propósito (sin
audio ni modelos): lo usan la etapa transcribe-track y la app, que mueve el deslizador en vivo.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_text_atomically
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
from zapada.works.work import WorkPaths

# Niveles de exigencia del umbral: de mucho más permisivo a mucho más estricto; 0 es el corte medido (TRN-07). Una
# nota que no pasa ni en el más permisivo tiene DISCARDED_LEVEL. La sensibilidad es el nivel con el signo cambiado.
MIN_LEVEL = -10
MAX_LEVEL = 10
DISCARDED_LEVEL = MIN_LEVEL - 1
DEFAULT_SENSITIVITY = 0
CANDIDATES_VERSION = 1
# Una sola voz: dos notas que arrancan a menos de 30 ms son la misma (queda la más fuerte); una nota que arranca
# corta a la anterior, salvo que caiga entera adentro y tenga menos de la mitad de su intensidad (un armónico).
SIMULTANEOUS_SECONDS = 0.03
OVERTONE_VELOCITY_RATIO = 0.5
MIN_NOTE_SECONDS = 0.05
NOTE_FIELDS = ("pitch", "start", "end", "velocity", "hand")


@dataclass(frozen=True)
class PresenceScores:
    """El nivel más alto en que una nota pasa cada prueba del umbral: tramos activos, sangrado y ruido."""

    silent: int
    bleed: int
    noise: int

    def failed_check(self, strictness: int) -> str | None:
        """La primera prueba que la nota no pasa en ese nivel (en el orden de TRN-07), o None si pasa las 3."""
        for check, level in (("silent", self.silent), ("bleed", self.bleed), ("noise", self.noise)):
            if level < strictness:
                return check
        return None

    def to_list(self) -> list[int]:
        return [self.silent, self.bleed, self.noise]


@dataclass(frozen=True)
class NoteCandidates:
    """Todo lo que dio un motor para una pista: las notas que se ven en alguna sensibilidad (con su puntaje en
    `presence`), los puntajes de las demás y lo que cuenta su entrada en tracks.json."""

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


@dataclass(frozen=True)
class NoteChoice:
    """Las notas que se ven con una sensibilidad y cuántas no, por prueba."""

    notes: list[dict]
    dropped_silent: int
    dropped_bleed: int
    dropped_noise: int


def clamp_sensitivity(value: object) -> int:
    """Una sensibilidad válida: un entero entre -10 y 10; cualquier otra cosa es la de por defecto."""
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_SENSITIVITY
    return max(MIN_LEVEL, min(MAX_LEVEL, value))


def scores_of(note: dict) -> PresenceScores:
    return PresenceScores(*note["presence"])


def split_candidates(notes: list[dict], scores: list[PresenceScores]) -> tuple[list[dict], list[PresenceScores]]:
    """Las notas que se ven en alguna sensibilidad, con su puntaje adentro, y los puntajes de las que no."""
    kept, discarded = [], []
    for note, score in zip(notes, scores, strict=True):
        if score.failed_check(MIN_LEVEL) is None:
            kept.append({**{key: note.get(key) for key in NOTE_FIELDS}, "presence": score.to_list()})
        else:
            discarded.append(score)
    return kept, discarded


def reduce_to_one_voice(notes: list[dict]) -> list[dict]:
    """Una nota a la vez (ver SIMULTANEOUS_SECONDS y OVERTONE_VELOCITY_RATIO); las que quedan muy cortas se van."""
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
    """Las notas que pasan el umbral con esa sensibilidad (y una sola voz en las monofónicas, después) y las que no."""
    strictness = -clamp_sensitivity(sensitivity)
    counts = {"silent": 0, "bleed": 0, "noise": 0}
    kept = []
    for note in candidates.notes:
        reason = scores_of(note).failed_check(strictness)
        if reason is None:
            kept.append({key: note[key] for key in NOTE_FIELDS})
        else:
            counts[reason] += 1
    for score in candidates.discarded:
        counts[score.failed_check(strictness)] += 1
    notes = reduce_to_one_voice(kept) if candidates.mode == MONOPHONIC else kept
    return NoteChoice(notes, counts["silent"], counts["bleed"], counts["noise"])


def write_candidates(path: Path, candidates: NoteCandidates) -> None:
    """Las notas van en el orden del motor y sin redondear: así la sensibilidad 0 da exactamente las notas de TRN-07."""
    payload = {"version": CANDIDATES_VERSION, "source": candidates.source, "engine": candidates.engine,
               "engine_version": candidates.engine_version, "instrument": candidates.instrument,
               "mode": candidates.mode, "dropped_out_of_range": candidates.dropped_out_of_range,
               "seconds": candidates.seconds, "created": candidates.created, "notes": candidates.notes,
               "discarded": [score.to_list() for score in candidates.discarded]}
    if candidates.pitch_curve is not None:
        payload["pitch_curve"] = candidates.pitch_curve
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def is_valid_scores(value: object) -> bool:
    return (isinstance(value, list) and len(value) == 3
            and all(isinstance(level, int) and DISCARDED_LEVEL <= level <= MAX_LEVEL for level in value))


def read_candidates(path: Path) -> NoteCandidates:
    """Los candidatos de un motor; CodedError `note-candidates-unreadable` si faltan o no se entienden."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CodedError("note-candidates-unreadable", str(error), path=str(path)) from error
    try:
        if payload.get("version") != CANDIDATES_VERSION:
            raise ValueError(f"versión inesperada: {payload.get('version')!r}")
        notes = payload["notes"]
        discarded = payload["discarded"]
        if not all(isinstance(note, dict) and is_valid_scores(note.get("presence"))
                   and all(key in note for key in NOTE_FIELDS) for note in notes):
            raise ValueError("una nota sin sus campos o su puntaje")
        if not all(is_valid_scores(score) for score in discarded):
            raise ValueError("un puntaje descartado inválido")
        return NoteCandidates(str(payload["source"]), str(payload["engine"]), str(payload.get("engine_version", "")),
                              str(payload["instrument"]), str(payload["mode"]),
                              int(payload.get("dropped_out_of_range", 0)), float(payload.get("seconds", 0.0)),
                              str(payload.get("created", "")), notes,
                              [PresenceScores(*score) for score in discarded], payload.get("pitch_curve"))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise CodedError("note-candidates-unreadable", str(error), path=str(path)) from error


def candidate_record(paths: WorkPaths, path: Path, candidates: NoteCandidates) -> dict:
    """El registro de un motor en `candidates` de tracks.json."""
    return {"file": str(path.relative_to(paths.root)), "engine_version": candidates.engine_version,
            "seconds": candidates.seconds, "created": candidates.created}


def write_note_choice(paths: WorkPaths, track: str, candidates: NoteCandidates, sensitivity: int) -> NoteChoice:
    """Reescribe las notas activas de la pista (notes.json y .mid) con lo que se ve en esa sensibilidad."""
    choice = choose_notes(candidates, sensitivity)
    write_track_notes(track_notes_file(paths, track), candidates.source, choice.notes, candidates.pitch_curve)
    write_track_midi(track_midi_file(paths, track), choice.notes, candidates.mode)
    return choice


def chosen_fields(candidates: NoteCandidates, choice: NoteChoice, sensitivity: int) -> dict:
    """Los campos de tracks.json que dependen del motor activo (con su modo: una sección con SwiftF0 va con una sola
    voz) y de la sensibilidad."""
    return {"engine": candidates.engine, "engine_version": candidates.engine_version, "mode": candidates.mode,
            "notes": len(choice.notes), "dropped_out_of_range": candidates.dropped_out_of_range,
            "dropped_silent": choice.dropped_silent, "dropped_bleed": choice.dropped_bleed,
            "dropped_noise": choice.dropped_noise, "sensitivity": clamp_sensitivity(sensitivity)}


def has_candidates(entry: dict | None) -> bool:
    """Whether a tracks.json entry can be adjusted: it has candidates. An entry without a `candidates` object (written
    when every transcription kept only its active notes) cannot."""
    return isinstance(entry, dict) and isinstance(entry.get("candidates"), dict) and bool(entry["candidates"])


def read_track_candidates(paths: WorkPaths, track: str, engine: str) -> NoteCandidates:
    """Los candidatos de un motor ya transcripto de la pista, según su registro en tracks.json."""
    entry = read_tracks_manifest(paths)["tracks"].get(track)
    record = entry["candidates"].get(engine) if has_candidates(entry) else None
    if not isinstance(record, dict) or not isinstance(record.get("file"), str):
        raise CodedError("note-candidates-unreadable", f"sin candidatos de {engine}",
                         path=str(candidates_file(paths, track, engine)))
    return read_candidates(paths.root / record["file"])


def apply_note_choice(paths: WorkPaths, track: str, engine: str, sensitivity: int) -> dict:
    """Deja activo un motor ya transcripto con una sensibilidad: reescribe las notas de la pista y su entrada en
    tracks.json, sin modelos. Devuelve la entrada nueva."""
    candidates = read_track_candidates(paths, track, engine)
    choice = write_note_choice(paths, track, candidates, sensitivity)
    entry = read_tracks_manifest(paths)["tracks"][track]
    updated = {**entry, **chosen_fields(candidates, choice, sensitivity)}
    record_track(paths, track, updated)
    return updated
