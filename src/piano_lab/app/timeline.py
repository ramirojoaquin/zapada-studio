"""Línea de tiempo de toda la obra: marcadores, loops guardados, loop A-B y cabezal; clic para buscar."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from piano_lab.app import theme
from piano_lab.app.clock import PlaybackClock
from piano_lab.app.markers_store import MarkersData
from piano_lab.app.piano_roll import format_time

TIMELINE_HEIGHT = 64
SIDE_MARGIN = 12
BAR_TOP = 30
BAR_HEIGHT = 18
MARKER_SNAP_PIXELS = 7
DOWNBEAT_COLOR = QColor(167, 139, 250, 200)


def time_to_x(seconds: float, duration: float, width: float) -> float:
    usable = max(1.0, width - 2 * SIDE_MARGIN)
    return SIDE_MARGIN + (seconds / duration) * usable if duration > 0 else SIDE_MARGIN


def x_to_time(x: float, duration: float, width: float) -> float:
    usable = max(1.0, width - 2 * SIDE_MARGIN)
    return max(0.0, min(duration, (x - SIDE_MARGIN) / usable * duration))


class TimelineWidget(QWidget):
    seek_requested = Signal(float)

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clock = clock
        self.markers = MarkersData()
        self.loop_range: tuple[float, float] | None = None
        self.setFixedHeight(TIMELINE_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._font = QFont()
        self._font.setPixelSize(11)

    def set_markers(self, data: MarkersData) -> None:
        self.markers = data
        self.update()

    def set_loop_range(self, loop_range: tuple[float, float] | None) -> None:
        self.loop_range = loop_range
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        duration = self.clock.duration
        width = float(self.width())
        painter.fillRect(self.rect(), theme.SURFACE)
        bar = QRectF(SIDE_MARGIN, BAR_TOP, max(1.0, width - 2 * SIDE_MARGIN), BAR_HEIGHT)
        painter.fillRect(bar, QColor("#2c313b"))
        if duration <= 0:
            painter.end()
            return
        for loop in self.markers.loops:
            x0, x1 = time_to_x(loop.start, duration, width), time_to_x(loop.end, duration, width)
            painter.fillRect(QRectF(x0, BAR_TOP, x1 - x0, BAR_HEIGHT), QColor(111, 217, 143, 90))
        if self.loop_range is not None:
            x0 = time_to_x(self.loop_range[0], duration, width)
            x1 = time_to_x(self.loop_range[1], duration, width)
            painter.fillRect(QRectF(x0, BAR_TOP, x1 - x0, BAR_HEIGHT), QColor(76, 194, 255, 140))
        now = self.clock.now()
        played = time_to_x(now, duration, width)
        painter.fillRect(QRectF(SIDE_MARGIN, BAR_TOP + BAR_HEIGHT - 3, played - SIDE_MARGIN, 3), theme.ACCENT)
        painter.setFont(self._font)
        self._paint_downbeats(painter, duration, width)
        self._paint_markers(painter, duration, width)
        painter.setPen(QPen(theme.DANGER, 2))
        painter.drawLine(QPointF(played, BAR_TOP - 4), QPointF(played, BAR_TOP + BAR_HEIGHT + 4))
        painter.setPen(theme.TEXT_MUTED)
        painter.drawText(QPointF(SIDE_MARGIN, TIMELINE_HEIGHT - 4), f"{format_time(now)} / {format_time(duration)}")
        painter.end()

    def _paint_downbeats(self, painter: QPainter, duration: float, width: float) -> None:
        painter.setPen(QPen(DOWNBEAT_COLOR, 1))
        for downbeat in self.markers.downbeats:
            x = time_to_x(downbeat.time, duration, width)
            painter.drawLine(QPointF(x, BAR_TOP + 4), QPointF(x, BAR_TOP + BAR_HEIGHT))

    def _paint_markers(self, painter: QPainter, duration: float, width: float) -> None:
        last_label_right = -1e9
        for marker in self.markers.markers:
            x = time_to_x(marker.time, duration, width)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.ACCENT_WARM)
            painter.drawPolygon(QPolygonF([QPointF(x - 5, BAR_TOP - 1), QPointF(x + 5, BAR_TOP - 1),
                                           QPointF(x, BAR_TOP + 8)]))
            painter.setPen(QPen(theme.ACCENT_WARM, 1))
            painter.drawLine(QPointF(x, BAR_TOP + 8), QPointF(x, BAR_TOP + BAR_HEIGHT))
            if marker.label and x > last_label_right + 6:
                painter.setPen(theme.TEXT)
                painter.drawText(QPointF(x + 7, BAR_TOP - 6), marker.label[:22])
                last_label_right = x + 7 + painter.fontMetrics().horizontalAdvance(marker.label[:22])

    def _target_time(self, x: float) -> float:
        duration, width = self.clock.duration, float(self.width())
        for marker in self.markers.markers:
            if abs(time_to_x(marker.time, duration, width) - x) <= MARKER_SNAP_PIXELS:
                return marker.time
        return x_to_time(x, duration, width)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.clock.duration > 0:
            self.seek_requested.emit(self._target_time(event.position().x()))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton and self.clock.duration > 0:
            self.seek_requested.emit(x_to_time(event.position().x(), self.clock.duration, float(self.width())))
