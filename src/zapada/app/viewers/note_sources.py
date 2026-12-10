"""Lectura de una fuente de notas de la obra (sin Qt): las notas en arreglos con su mano, el pedal y los compases del
mapa de tempo. La usan la carga de la obra, en procesos aparte (`app/work/work_loader.py`), y la exportación de video."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.app.viewers.note_index import NoteArrays, build_note_arrays
from zapada.errors import CodedError
from zapada.transcription.hand_overrides import HandOverrideSet
from zapada.transcription.hands import split_hands
from zapada.transcription.notes_io import hands_file_for, read_hand_overrides, read_notes_file


def load_measure_times(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Tiempos y números de compás de score/<fuente>.tempo.json; vacíos si el archivo no existe o no se entiende."""
    if not path.is_file():
        return np.zeros(0), np.zeros(0, dtype=np.int32)
    try:
        measures = json.loads(path.read_text(encoding="utf-8"))["measures"]
        times = np.array([float(measure["time"]) for measure in measures], dtype=np.float64)
        numbers = np.array([int(measure["number"]) for measure in measures], dtype=np.int32)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise CodedError("tempo-map-unreadable", str(error), path=str(path)) from error
    order = np.argsort(times, kind="stable")
    return times[order], numbers[order]


def assign_hands(notes: list[dict]) -> list[dict]:
    """La mano de cada nota; si el archivo no la trae, se reparte por altura (zapada.transcription.hands)."""
    if notes and not all(note.get("hand") in ("L", "R") for note in notes):
        return [dict(note, hand=hand) for note, hand in zip(notes, split_hands(notes), strict=True)]
    return notes


@dataclass(frozen=True)
class NoteSourceData:
    """Una fuente leída: notas en arreglos, pedal y compases de su mapa de tempo (vacíos si no hay o no se pudo
    leer; `measures_error` dice por qué)."""

    name: str
    modified_ns: int
    arrays: NoteArrays
    pedal: list[dict]
    measure_times: np.ndarray
    measure_numbers: np.ndarray
    measures_error: str = ""
    overrides: HandOverrideSet | None = None


def read_note_source(name: str, notes_path: Path, tempo_path: Path) -> NoteSourceData:
    modified_ns = notes_path.stat().st_mtime_ns
    notes, pedal = read_notes_file(notes_path)
    overrides = read_hand_overrides(hands_file_for(notes_path))
    arrays = build_note_arrays(overrides.apply(assign_hands(notes)))
    measures_error = ""
    try:
        times, numbers = load_measure_times(tempo_path)
    except CodedError as error:
        times, numbers = np.zeros(0), np.zeros(0, dtype=np.int32)
        measures_error = str(error)
    return NoteSourceData(name, modified_ns, arrays, pedal, times, numbers, measures_error, overrides)
