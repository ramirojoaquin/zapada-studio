"""Carga de las fuentes de notas de una obra fuera de la interfaz (sin Qt).

Repartir las manos de una fuente que no las trae (audio, video) es Python puro, unos 50 ms por obra, y con el GIL
un hilo igual le quitaría tiempo a la interfaz. Por eso cada fuente se lee (`note_sources.read_note_source`) en un
proceso aparte, que devuelve solo arreglos de numpy. Este módulo no importa Qt: los procesos hijos arrancan livianos."""
from __future__ import annotations

import json
import logging
import multiprocessing
import os
from concurrent.futures import Future, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass
from pathlib import Path

from zapada.app.viewers.note_sources import NoteSourceData, read_note_source
from zapada.errors import CodedError, ErrorInfo
from zapada.runtime.processes import exit_with_parent

logger = logging.getLogger(__name__)

MAX_PROCESSES = 2


def background_process_count(cpu_count: int | None) -> int:
    """Hasta dos procesos (una obra se ve con dos fuentes a la vez como mucho) y nunca más de un octavo de los núcleos."""
    return max(1, min(MAX_PROCESSES, (cpu_count or 1) // 8))


PROCESS_COUNT = background_process_count(os.cpu_count())
_executor: ProcessPoolExecutor | None = None


def process_pool() -> ProcessPoolExecutor:
    """Procesos creados con spawn, igual en Linux y en Windows: un fork de un proceso con hilos de Qt no es seguro."""
    global _executor
    if _executor is None:
        _executor = ProcessPoolExecutor(max_workers=PROCESS_COUNT, mp_context=multiprocessing.get_context("spawn"),
                                        initializer=exit_with_parent, initargs=(os.getpid(),))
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
    todo. Una fuente rota no frena a las demás.

    A process that dies (out of memory, a crash in a native library) breaks the whole pool for good: the pool is
    replaced and the reading runs once more, so the next works still load their notes."""
    try:
        return _read_sources(requests)
    except BrokenProcessPool as error:
        logger.warning("The note reading processes stopped (%s): starting new ones", error)
        shutdown_process_pool()
        return _read_sources(requests)


def _read_sources(requests: list[tuple[str, Path, Path]]) -> WorkSources:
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
