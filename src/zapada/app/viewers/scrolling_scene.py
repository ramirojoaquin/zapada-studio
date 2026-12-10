"""Lo común de los visores que pasan de derecha a izquierda con el cabezal fijo (batería y voz, VIS-16 y VIS-17): la
ventana de tiempo con su zoom, la columna de rótulos a la izquierda y, en pantalla, clic para buscar y rueda para el
zoom. El cabezal queda a la misma fracción del ancho que en el rollo y la tablatura (`piano_roll.window_bounds`)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Signal
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.ui.gpu import RhiCanvas
from zapada.app.viewers.piano.piano_roll import window_bounds
from zapada.audio.playback_clock import PlaybackClock

ZOOM_FACTOR = 0.85


class ScrollingScene:
    """Ventana de tiempo de una escena. No es un widget: usa width(), height() y update() de su superficie."""

    label_column_width = 0.0
    min_window_seconds = 2.0
    max_window_seconds = 20.0

    def _init_scrolling(self, clock: PlaybackClock, window_seconds: float) -> None:
        self.clock = clock
        self.window_seconds = window_seconds

    def set_window_seconds(self, seconds: float) -> None:
        self.window_seconds = max(self.min_window_seconds, min(self.max_window_seconds, seconds))
        self.update()

    def zoom(self, steps: float) -> None:
        """Más pasos, menos segundos en la ventana (más cerca)."""
        self.set_window_seconds(self.window_seconds * (ZOOM_FACTOR ** steps))

    def plot_rect(self) -> QRectF:
        left = self.label_column_width
        return QRectF(left, 0.0, max(1.0, self.width() - left), max(1.0, self.height()))

    def visible_window(self) -> tuple[float, float]:
        return window_bounds(self.clock.now(), self.window_seconds)

    def time_at_x(self, x: float) -> float:
        plot = self.plot_rect()
        start, end = self.visible_window()
        return start + (x - plot.left()) / plot.width() * (end - start)


class ScrollingCanvas(RhiCanvas):
    """El widget QRhi de una escena con ventana de tiempo: clic o arrastre para buscar, rueda para el zoom."""

    seek_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(880, 260)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.position().x() >= self.label_column_width:
            self.seek_requested.emit(max(0.0, self.time_at_x(event.position().x())))

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120
        if steps:
            self.zoom(steps)
