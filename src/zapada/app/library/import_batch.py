"""Import queue (COMP-22): several works (a playlist, several search results) are imported in series, each one whole
(download, process and wait for the mode decision) before the next one starts. Steps are never grouped by model
across works (PERF-01): the job queue only sees the current import.

What waits lives only in the app's memory: closing it loses it (what was already imported stays in the library).
"""
from __future__ import annotations

import logging
import weakref
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.library.import_session import ImportSession, NewWorkRequest
from zapada.app.tasks.jobs import JobQueue

logger = logging.getLogger(__name__)


class ImportBatch(QObject):
    """`changed` is emitted when what waits or the current import changes (the jobs panel shows it). `start_import` is a
    method of whoever creates the queue: it starts an import and returns its session (None if it could not). It is
    kept as a weak reference so it does not form a cycle with the window, which is freed at once on close."""

    changed = Signal()

    def __init__(self, queue: JobQueue, start_import: Callable[[NewWorkRequest], ImportSession | None],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self._start_import = weakref.WeakMethod(start_import)
        self.waiting: list[NewWorkRequest] = []
        self.current: ImportSession | None = None
        self.current_request: NewWorkRequest | None = None

    @property
    def is_busy(self) -> bool:
        return self.current is not None or bool(self.waiting)

    def add(self, requests: list[NewWorkRequest]) -> None:
        """Adds works at the end of the queue; if no import is running, starts the first one."""
        self.waiting.extend(requests)
        self.changed.emit()
        self._advance()

    def cancel_waiting(self, index: int) -> None:
        """Removes a work that has not started yet."""
        if 0 <= index < len(self.waiting):
            del self.waiting[index]
            self.changed.emit()

    def cancel_current(self) -> None:
        """Cancels the current import; the next one in the queue goes on."""
        if self.current is None:
            return
        self.current.cancel()

    def cancel_all(self) -> None:
        """Empties the queue and cancels the current import."""
        self.waiting.clear()
        self.cancel_current()
        self.changed.emit()

    def _advance(self) -> None:
        """Starts the next work if the previous one finished completely (or failed or was cancelled)."""
        if self.current is not None and self.current.is_active:
            return
        self._forget_current()
        while self.waiting and self.current is None:
            request = self.waiting.pop(0)
            start_import = self._start_import()
            session = start_import(request) if start_import is not None else None
            if session is None:
                logger.error("Could not start the import of %s: going on with the next one", request.source)
                continue
            self.current, self.current_request = session, request
            session.changed.connect(self._on_session_changed)
        self.changed.emit()

    def _forget_current(self) -> None:
        if self.current is not None:
            self.current.changed.disconnect(self._on_session_changed)
        self.current, self.current_request = None, None

    def _on_session_changed(self) -> None:
        """It is checked only once control returns to the event loop: the window queues the pipeline in the same
        notification that closes the fetch, and the session is not finished until it did."""
        QTimer.singleShot(0, self._advance)
