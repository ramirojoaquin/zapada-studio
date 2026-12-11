"""Loading the note sources of a work outside the interface (without Qt).

Splitting the hands of a source that does not carry them (audio, video) is pure Python, about 50 ms per work, and with
the GIL a thread would still take time from the interface. So each source is read (`note_sources.read_note_source`) in
a separate process, which returns only numpy arrays. This module does not import Qt: the child processes start light."""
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
    """Up to two processes (a work shows two sources at once at most) and never more than an eighth of the cores."""
    return max(1, min(MAX_PROCESSES, (cpu_count or 1) // 8))


PROCESS_COUNT = background_process_count(os.cpu_count())
_executor: ProcessPoolExecutor | None = None


def process_pool() -> ProcessPoolExecutor:
    """Processes created with spawn, the same on Linux and Windows: forking a process with Qt threads is not safe."""
    global _executor
    if _executor is None:
        _executor = ProcessPoolExecutor(max_workers=PROCESS_COUNT, mp_context=multiprocessing.get_context("spawn"),
                                        initializer=exit_with_parent, initargs=(os.getpid(),))
    return _executor


def warm_up() -> None:
    """Nothing: each process that runs it has already imported this module (numpy, mido, the geometry), the slow
    part."""


def start_process_pool() -> list[Future]:
    """Starts every process while the window appears: the pool creates one per request while none is free, and one
    created only when a work opens delayed the load by about 120 ms."""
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
    """What a load returns: the sources read and the ones that failed (with their error, to report it)."""

    sources: list[NoteSourceData]
    failures: list[SourceFailure]


def _modified_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return -1


def load_work_sources(requests: list[tuple[str, Path, Path]]) -> WorkSources:
    """Runs in a background thread: hands each source (name, notes, tempo map) to the processes and waits for all of
    them. A broken source does not stop the others.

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
