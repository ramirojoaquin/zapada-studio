"""Adaptador Qt del historial de práctica: mide el tiempo que suena la obra y lo guarda en `practice.json` por tramos
(misma velocidad y mismo loop). La cuenta y el archivo están en `practice_log.py`, sin Qt."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.player.controller import PlayerController
from zapada.app.work import practice_log
from zapada.app.work.practice_log import LoopSummary, PracticeData, PracticeEntry, PracticeLogError
from zapada.app.work.wait_session import WaitSession
from zapada.audio.click import ClickSettings

logger = logging.getLogger(__name__)

TICK_INTERVAL_MS = 1000
FLUSH_INTERVAL_SECONDS = 30.0
MIN_SEGMENT_SECONDS = 1.0


class PracticeJournal(QObject):
    """Acumula el tiempo de reproducción de la obra abierta y lo escribe cuando cambia el tramo (pausa, otro loop u otra
    velocidad), cada 30 s y al cerrar."""

    changed = Signal()
    error_occurred = Signal(object)

    def __init__(self, controller: PlayerController, wait_session: WaitSession,
                 today: Callable[[], date] = date.today, clock: Callable[[], float] = time.monotonic,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.wait_session = wait_session
        self._today = today
        self._clock = clock
        self._path: Path | None = None
        self.data = PracticeData()
        self._seconds = 0.0
        self._last_tick: float | None = None
        self._segment_speed = controller.speed_percent
        self._segment_loop = self._current_loop()
        self._counted = (0, 0, 0, 0)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_INTERVAL_MS)
        self._timer.timeout.connect(self.tick)
        controller.pause_changed.connect(self._on_pause_changed)
        controller.loop_changed.connect(lambda _start, _end: self._start_new_segment())
        controller.speed_changed.connect(lambda _percent: self._start_new_segment())

    def open(self, path: Path | None) -> None:
        """Cierra lo que había y carga el historial de la obra; sin ruta, no registra nada."""
        self.close()
        self._path = path
        self.data = PracticeData()
        if path is not None:
            try:
                self.data = practice_log.read_practice_file(path)
            except PracticeLogError as error:
                logger.warning("No se pudo leer el historial de práctica: %s", error)
                self.error_occurred.emit(error.info)
        self._reset_segment()
        if path is not None:
            self._timer.start()
        self.changed.emit()

    def close(self) -> None:
        self._timer.stop()
        self._flush()
        self._path = None

    def settings(self) -> practice_log.PracticeSettings:
        return self.data.settings

    def save_click_settings(self, click: ClickSettings) -> None:
        self.data.settings = replace(self.data.settings, click=click)
        self._write()

    def save_tolerance(self, tolerance_ms: int | None) -> None:
        self.data.settings = replace(self.data.settings, tolerance_ms=tolerance_ms)
        self._write()

    def total_seconds(self) -> float:
        return practice_log.total_seconds(self.data.entries) + self._seconds

    def week_seconds(self) -> float:
        return practice_log.week_seconds(self.data.entries, self._today()) + self._seconds

    def day_streak(self) -> int:
        return practice_log.day_streak(self.data.entries, self._today())

    def loop_summaries(self) -> list[LoopSummary]:
        return practice_log.summarize_loops(self.data.entries)

    def clear_history(self) -> None:
        self.data.entries = []
        self._reset_segment()
        self._write()
        self.changed.emit()

    def tick(self) -> None:
        """Suma el tiempo desde el último llamado si la obra está sonando; se llama cada segundo."""
        now = self._clock()
        if self._last_tick is not None and self.controller.clock.is_playing and not self.controller.is_counting_in():
            self._seconds += now - self._last_tick
        self._last_tick = now
        if self._seconds >= FLUSH_INTERVAL_SECONDS:
            self._flush()
        self.changed.emit()

    def _current_loop(self) -> tuple[float, float] | None:
        start, end = self.controller.loop_start, self.controller.loop_end
        return (start, end) if start is not None and end is not None else None

    def _on_pause_changed(self, is_paused: bool) -> None:
        self.tick()
        if is_paused:
            self._flush()

    def _start_new_segment(self) -> None:
        self.tick()
        self._flush()
        self._segment_speed = self.controller.speed_percent
        self._segment_loop = self._current_loop()

    def _reset_segment(self) -> None:
        self._seconds = 0.0
        self._last_tick = self._clock()
        self._segment_speed = self.controller.speed_percent
        self._segment_loop = self._current_loop()
        self._counted = self._wait_counts()

    def _wait_counts(self) -> tuple[int, int, int, int]:
        total = self.wait_session.stats().total()
        return total.hits, total.wrong, total.chords_ok, total.chords_total

    def _flush(self) -> None:
        """Pasa el tramo en curso al historial (junto al anterior si es el mismo día, velocidad y loop) y lo guarda."""
        if self._path is None:
            return
        counts = self._wait_counts()
        # Reiniciar los conteos del modo espera los baja: el tramo empieza de cero.
        delta = counts if any(now < before for now, before in zip(counts, self._counted, strict=True)) else tuple(
            now - before for now, before in zip(counts, self._counted, strict=True))
        self._counted = counts
        if self._seconds < MIN_SEGMENT_SECONDS and not any(delta):
            self._seconds = 0.0
            return
        entry = PracticeEntry(self._today(), self._seconds, self._segment_speed, self._segment_loop, *delta)
        self._seconds = 0.0
        entries = self.data.entries
        if entries and self._is_same_stretch(entries[-1], entry):
            last = entries[-1]
            entries[-1] = replace(last, seconds=last.seconds + entry.seconds, hits=last.hits + entry.hits,
                                  wrong=last.wrong + entry.wrong, chords_ok=last.chords_ok + entry.chords_ok,
                                  chords_total=last.chords_total + entry.chords_total)
        else:
            entries.append(entry)
        self._write()

    @staticmethod
    def _is_same_stretch(first: PracticeEntry, second: PracticeEntry) -> bool:
        return (first.day == second.day and first.speed_percent == second.speed_percent
                and practice_log.is_same_loop(first.loop, second.loop))

    def _write(self) -> None:
        if self._path is None:
            return
        try:
            practice_log.write_practice_file(self._path, self.data)
        except PracticeLogError as error:
            logger.warning("No se pudo guardar el historial de práctica: %s", error)
            self.error_occurred.emit(error.info)
