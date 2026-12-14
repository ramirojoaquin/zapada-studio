"""What the viewers that scroll past a fixed playhead share (piano roll, tablature, strings, fingering, drums and
voice): the time window with its zoom, the label column on the left and, on screen, click to seek, wheel to zoom and
the tooltip of the note under the pointer (`hover_text_at`, the roll notes of `viewer_engine.RollLaneScene`).
The playhead sits at the same fraction of the width in all of them (`time_window.window_bounds`)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Signal
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from zapada.app.ui.gpu import RhiCanvas
from zapada.app.viewers.time_window import window_bounds
from zapada.audio.playback_clock import PlaybackClock

# Each wheel notch (or zoom step) keeps this share of the window: more steps, fewer seconds (closer).
ZOOM_FACTOR = 0.85
WHEEL_NOTCH = 120


def wheel_steps(event: QWheelEvent) -> float:
    """Zoom steps of a wheel event: whole notches for a mouse wheel, fractions for a high resolution touchpad."""
    return event.angleDelta().y() / WHEEL_NOTCH


class ScrollingScene:
    """The time window of a scene. Not a widget: it uses width(), height() and update() of its surface. Each scene
    sets its limits and its label column as class attributes."""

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
        """More steps, fewer seconds in the window (closer)."""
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

    def seek_time_at(self, x: float, y: float) -> float | None:
        """The time a click at (x, y) seeks to; None where a click does not seek (the label column)."""
        return self.time_at_x(x) if x >= self.label_column_width else None


class ScrollingCanvas(RhiCanvas):
    """The QRhi widget of a scene with a time window: click to seek, wheel to zoom, and the tooltip of the note under
    the pointer, announced with `note_hovered` (the roll hides its first time hint then)."""

    seek_requested = Signal(float)
    note_hovered = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self._hover_text = ""

    def hover_text_at(self, x: float, y: float) -> str:
        """What the tooltip says at (x, y): nothing, unless the scene has notes to describe."""
        return ""

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        text = self.hover_text_at(event.position().x(), event.position().y())
        if text == self._hover_text:
            return
        self._hover_text = text
        if not text:
            QToolTip.hideText()
            return
        QToolTip.showText(event.globalPosition().toPoint(), text, self)
        self.note_hovered.emit()

    def leaveEvent(self, event) -> None:
        self._hover_text = ""
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(880, 260)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        seconds = self.seek_time_at(event.position().x(), event.position().y())
        if seconds is not None:
            self.seek_requested.emit(max(0.0, seconds))

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = wheel_steps(event)
        if steps:
            self.zoom(steps)
