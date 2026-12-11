"""Garbage collection of cycles only on the interface thread.

Python's automatic collection runs on the thread that makes the allocation that exceeds the threshold, and the app
has several Python threads that allocate all the time: mpv's event thread, the ones that read the mixer's and the
live piano's replies, the background QThreadPool. A closed widget left in a reference cycle (a child that stores
something that mentions its owner) is cyclic garbage with Qt objects inside. If a background thread frees that
cycle, PySide defers deleting the Qt object to the main thread on objects Qt already destroyed and the process
ends with a segfault in Shiboken::BindingManager::runDeletionInMainThread.

The work view and the main window no longer leave cycles (docs/app.md); this is the safety net for the next one:
the app turns off automatic collection and collects on the main thread with a QTimer, by generations and with
Python's same thresholds. The cost is the same as automatic collection's, only the thread changes."""
from __future__ import annotations

import gc
import logging
import threading

from PySide6.QtCore import QCoreApplication, QObject, QTimer

logger = logging.getLogger(__name__)

COLLECT_INTERVAL_MS = 250


def collect_due_generation() -> int:
    """Collects the generation that automatic collection would have reached with what was allocated since the
    previous pass (a burst between two passes counts as the young collections it would have triggered); returns
    the freed objects, 0 if no generation asked for it."""
    thresholds = gc.get_threshold()
    counts = gc.get_count()
    if counts[0] <= thresholds[0]:
        return 0
    generation = 0
    collections = counts[0] // (thresholds[0] + 1)
    while generation + 1 < len(counts):
        pending = counts[generation + 1] + collections
        if pending <= thresholds[generation + 1]:
            break
        generation += 1
        collections = pending // (thresholds[generation] + 1)
    return gc.collect(generation)


class MainThreadCollector(QObject):
    """With automatic collection off, checks the thresholds every COLLECT_INTERVAL_MS on the main thread."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(COLLECT_INTERVAL_MS)
        self._timer.timeout.connect(collect_due_generation)
        self._timer.start()
        gc.disable()


def install_main_thread_collector(application: QCoreApplication) -> MainThreadCollector:
    """Once per QApplication, from the main thread."""
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("La recolección de basura se instala desde el hilo principal")
    existing = application.findChild(MainThreadCollector)
    if existing is not None:
        return existing
    logger.info("Recolección de basura automática apagada: se recolecta en el hilo principal cada %d ms",
                COLLECT_INTERVAL_MS)
    return MainThreadCollector(application)
