"""Lectura de las fuentes de notas de una obra fuera de la interfaz (sin Qt).

Repartir las manos de una fuente que no las trae (audio, video) es Python puro, unos 50 ms por obra, y con el GIL
un hilo igual le quitaría tiempo a la interfaz. Por eso cada fuente se lee en un proceso aparte, que devuelve solo
arreglos de numpy. Este módulo no importa Qt: los procesos hijos arrancan livianos."""
from __future__ import annotations

import json
import multiprocessing
import os
from concurrent.futures import Future, ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from piano_lab.app.key_geometry import GeometryError, KeyboardCalibration
from piano_lab.app.note_index import NoteArrays, build_note_arrays
from piano_lab.hand_overrides import HandOverrideSet
from piano_lab.hands import split_hands
from piano_lab.notes_io import hands_file_for, read_hand_overrides, read_notes_file

MAX_PROCESSES = 2


def load_measure_times(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Tiempos y números de compás de score/<fuente>.tempo.json; vacíos si el archivo no existe o no se entiende."""
    if not path.is_file():
        return np.zeros(0), np.zeros(0, dtype=np.int32)
    try:
        measures = json.loads(path.read_text(encoding="utf-8"))["measures"]
        times = np.array([float(measure["time"]) for measure in measures], dtype=np.float64)
        numbers = np.array([int(measure["number"]) for measure in measures], dtype=np.int32)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"No se pudo leer el mapa de tempo {path}: {error}") from error
    order = np.argsort(times, kind="stable")
    return times[order], numbers[order]


def assign_hands(notes: list[dict]) -> list[dict]:
    """La mano de cada nota; si el archivo no la trae, se reparte por altura (piano_lab.hands)."""
    if notes and not all(note.get("hand") in ("L", "R") for note in notes):
        return [dict(note, hand=hand) for note, hand in zip(notes, split_hands(notes))]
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
    except ValueError as error:
        times, numbers = np.zeros(0), np.zeros(0, dtype=np.int32)
        measures_error = str(error)
    return NoteSourceData(name, modified_ns, arrays, pedal, times, numbers, measures_error, overrides)


def read_calibration(path: Path) -> KeyboardCalibration | None:
    """Calibración del teclado del video, guardada por la transcripción de video en video.notes.json; None si
    no hay. Un archivo ilegible es un error (ValueError) para avisarlo."""
    if not path.is_file():
        return None
    try:
        with path.open(encoding="utf-8") as notes_file:
            keyboard = json.load(notes_file).get("keyboard")
        return KeyboardCalibration.from_dict(keyboard) if keyboard else None
    except (OSError, json.JSONDecodeError, GeometryError) as error:
        raise ValueError(f"Calibración de teclado ilegible en {path}: {error}") from error


def background_process_count(cpu_count: int | None) -> int:
    """Hasta dos procesos (una obra se ve con dos fuentes a la vez como mucho) y nunca más de un octavo de los núcleos."""
    return max(1, min(MAX_PROCESSES, (cpu_count or 1) // 8))


PROCESS_COUNT = background_process_count(os.cpu_count())
_executor: ProcessPoolExecutor | None = None


def process_pool() -> ProcessPoolExecutor:
    """Procesos creados con spawn, igual en Linux y en Windows: un fork de un proceso con hilos de Qt no es seguro."""
    global _executor
    if _executor is None:
        _executor = ProcessPoolExecutor(max_workers=PROCESS_COUNT, mp_context=multiprocessing.get_context("spawn"))
    return _executor


def warm_up() -> None:
    """Nada: cada proceso que lo corre ya importó este módulo (numpy, mido, la geometría), que es lo lento."""


def start_process_pool() -> list[Future]:
    """Arranca todos los procesos mientras la ventana aparece: el pool crea uno por pedido mientras no haya
    libres, y uno creado recién al abrir una obra demoraba la carga unos 120 ms."""
    pool = process_pool()
    return [pool.submit(warm_up) for _ in range(PROCESS_COUNT)]


def shutdown_process_pool() -> None:
    global _executor
    if _executor is not None:
        _executor.shutdown(wait=True, cancel_futures=True)
        _executor = None


@dataclass(frozen=True)
class SourceFailure:
    name: str
    modified_ns: int
    error: str


@dataclass(frozen=True)
class WorkSources:
    """Lo que devuelve una carga: las fuentes leídas, las que fallaron (con su error, para avisarlo) y, si se
    pidió, la calibración del teclado del video."""

    sources: list[NoteSourceData]
    failures: list[SourceFailure]
    has_calibration: bool
    calibration: KeyboardCalibration | None = None
    calibration_error: str = ""


def _modified_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return -1


def load_work_sources(requests: list[tuple[str, Path, Path]], calibration_path: Path | None) -> WorkSources:
    """Corre en un hilo de fondo: reparte cada fuente (nombre, notas, mapa de tempo) y la calibración entre los
    procesos y espera todo. Una fuente rota no frena a las demás."""
    pool = process_pool()
    pending = [(name, notes_path, pool.submit(read_note_source, name, notes_path, tempo_path))
               for name, notes_path, tempo_path in requests]
    calibration_future = pool.submit(read_calibration, calibration_path) if calibration_path is not None else None
    sources: list[NoteSourceData] = []
    failures: list[SourceFailure] = []
    for name, notes_path, future in pending:
        try:
            sources.append(future.result())
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            failures.append(SourceFailure(name, _modified_ns(notes_path), str(error)))
    if calibration_future is None:
        return WorkSources(sources, failures, has_calibration=False)
    try:
        calibration = calibration_future.result()
    except ValueError as error:
        return WorkSources(sources, failures, has_calibration=True, calibration_error=str(error))
    return WorkSources(sources, failures, has_calibration=True, calibration=calibration)
