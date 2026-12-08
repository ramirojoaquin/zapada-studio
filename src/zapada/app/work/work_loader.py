"""Lectura de las fuentes de notas de una obra fuera de la interfaz (sin Qt).

Repartir las manos de una fuente que no las trae (audio, video) es Python puro, unos 50 ms por obra, y con el GIL
un hilo igual le quitaría tiempo a la interfaz. Por eso cada fuente se lee en un proceso aparte, que devuelve solo
arreglos de numpy. Este módulo no importa Qt: los procesos hijos arrancan livianos."""
from __future__ import annotations

import json
import multiprocessing
import os
import threading
import time
from concurrent.futures import Future, ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.app.viewers.note_index import NoteArrays, build_note_arrays
from zapada.errors import CodedError, ErrorInfo
from zapada.transcription.hand_overrides import HandOverrideSet
from zapada.transcription.hands import split_hands
from zapada.transcription.notes_io import hands_file_for, read_hand_overrides, read_notes_file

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


def background_process_count(cpu_count: int | None) -> int:
    """Hasta dos procesos (una obra se ve con dos fuentes a la vez como mucho) y nunca más de un octavo de los núcleos."""
    return max(1, min(MAX_PROCESSES, (cpu_count or 1) // 8))


PROCESS_COUNT = background_process_count(os.cpu_count())
PARENT_WATCH_SECONDS = 1.0
_executor: ProcessPoolExecutor | None = None


def _exit_with_parent(parent_pid: int) -> None:
    """Initializer de cada proceso del pool: un hilo vigila que os.getppid() siga siendo la app y, si la app murió
    (aunque sea abruptamente), el trabajador termina. Recibe el pid de la app para cubrir también una muerte previa
    al arranque del trabajador."""

    def exit_when_parent_gone() -> None:
        while os.getppid() == parent_pid:
            time.sleep(PARENT_WATCH_SECONDS)
        os._exit(0)

    threading.Thread(target=exit_when_parent_gone, name="vigilante-del-padre", daemon=True).start()


def process_pool() -> ProcessPoolExecutor:
    """Procesos creados con spawn, igual en Linux y en Windows: un fork de un proceso con hilos de Qt no es seguro."""
    global _executor
    if _executor is None:
        _executor = ProcessPoolExecutor(max_workers=PROCESS_COUNT, mp_context=multiprocessing.get_context("spawn"),
                                        initializer=_exit_with_parent, initargs=(os.getpid(),))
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
    error: ErrorInfo


@dataclass(frozen=True)
class WorkSources:
    """Lo que devuelve una carga: las fuentes leídas y las que fallaron (con su error, para avisarlo)."""

    sources: list[NoteSourceData]
    failures: list[SourceFailure]


def _modified_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return -1


def load_work_sources(requests: list[tuple[str, Path, Path]]) -> WorkSources:
    """Corre en un hilo de fondo: reparte cada fuente (nombre, notas, mapa de tempo) entre los procesos y espera
    todo. Una fuente rota no frena a las demás."""
    pool = process_pool()
    pending = [(name, notes_path, pool.submit(read_note_source, name, notes_path, tempo_path))
               for name, notes_path, tempo_path in requests]
    sources: list[NoteSourceData] = []
    failures: list[SourceFailure] = []
    for name, notes_path, future in pending:
        try:
            sources.append(future.result())
        except (CodedError, OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            failures.append(SourceFailure(name, _modified_ns(notes_path), ErrorInfo.from_exception(error)))
    return WorkSources(sources, failures)
