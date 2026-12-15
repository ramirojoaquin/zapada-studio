"""Aligning corrected verses with the voice in the background: the corrections of a short while go in one `lyrics`
job (one model load), never two at once."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

from zapada.app.work.stage_slots import weak_callable

QUIET_MILLISECONDS = 3000


class LyricsRealignScheduler(QObject):
    """`request()` after each correction. When `QUIET_MILLISECONDS` pass without another one, `enqueue` gets the
    verses still marked (`pending_verses`, read from lyrics.json) to queue 1 job. While that job has not ended,
    corrections wait and go in the next one (`job_ended`)."""

    def __init__(self, pending_verses: Callable[[], list[int]], enqueue: Callable[[list[int]], None],
                 quiet_milliseconds: int = QUIET_MILLISECONDS, parent: QObject | None = None) -> None:
        super().__init__(parent)
        # Bound methods of the work view, its parent: held weakly so the view and its scheduler make no cycle.
        self._pending_verses = weak_callable(pending_verses, [])
        self._enqueue = weak_callable(enqueue, None)
        self._is_busy = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(quiet_milliseconds)
        self._timer.timeout.connect(self._fire)

    def request(self) -> None:
        self._timer.start()

    def is_busy(self) -> bool:
        return self._is_busy

    def job_ended(self) -> None:
        """The job ended (well or not): the verses that are still marked, if any, go in a new one."""
        was_busy, self._is_busy = self._is_busy, False
        if was_busy and self._pending_verses():
            self._timer.start()

    def cancel(self) -> None:
        """The work closed: nothing is queued for it any more."""
        self._timer.stop()
        self._is_busy = False

    def _fire(self) -> None:
        if self._is_busy:
            return
        verses = self._pending_verses()
        if verses:
            self._is_busy = True
            self._enqueue(verses)
