"""Barra de progreso de toda la obra: marcadores, loops guardados, loop A-B, compases y cabezal.
Clic o arrastre para buscar; al pasar el mouse muestra el tiempo bajo el puntero."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.ui import theme
from zapada.app.ui.layout_direction import keep_left_to_right
from zapada.app.viewers.piano.piano_roll import format_time
from zapada.audio.playback_clock import PlaybackClock
from zapada.works.markers import MarkersData

TIMELINE_HEIGHT = 48
SIDE_MARGIN = 12
TRACK_Y = 32
TRACK_HEIGHT = 4
TRACK_HOVER_HEIGHT = 8
THUMB_RADIUS = 7
MARKER_SNAP_PIXELS = 7
DOWNBEAT_COLOR = theme.DOWNBEAT_COLOR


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
        keep_left_to_right(self)
        self.clock = clock
        self.markers = MarkersData()
        self.loop_range: tuple[float, float] | None = None
        self.loop_start: float | None = None
        self.hover_x: float | None = None
        self.is_dragging = False
        self.setFixedHeight(TIMELINE_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._font = theme.ui_font(theme.FONT_SIZE_CAPTION)
        self._time_font = theme.tabular_font(theme.FONT_SIZE_CAPTION, QFont.Weight.DemiBold)
        self._painted_playhead: int | None = None

    def set_markers(self, data: MarkersData) -> None:
        self.markers = data
        self.update()

    def set_loop_range(self, loop_range: tuple[float, float] | None, loop_start: float | None = None) -> None:
        self.loop_range = loop_range
        self.loop_start = loop_start
        self.update()

    def _playhead_pixel(self) -> int:
        x = time_to_x(self.clock.now(), self.clock.duration, float(self.width()))
        return round(x * self.devicePixelRatioF())

    def refresh_playhead(self) -> None:
        """Repinta solo si el cabezal se movió al menos un píxel físico: repintar un widget común obliga a subir
        de nuevo toda la ventana a la GPU, y a 60 cuadros por segundo eso se nota."""
        if self._playhead_pixel() != self._painted_playhead:
            self.update()

    def paintEvent(self, _event) -> None:
        self._painted_playhead = self._playhead_pixel()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        duration = self.clock.duration
        width = float(self.width())
        is_hot = self.hover_x is not None or self.is_dragging
        track_height = TRACK_HOVER_HEIGHT if is_hot else TRACK_HEIGHT
        track = QRectF(SIDE_MARGIN, TRACK_Y - track_height / 2, max(1.0, width - 2 * SIDE_MARGIN), track_height)
        path = QPainterPath()
        path.addRoundedRect(track, track_height / 2, track_height / 2)
        painter.fillPath(path, theme.BORDER_STRONG)
        if duration <= 0:
            painter.end()
            return
        painter.save()
        painter.setClipPath(path)
        for loop in self.markers.loops:
            x0, x1 = time_to_x(loop.start, duration, width), time_to_x(loop.end, duration, width)
            painter.fillRect(QRectF(x0, track.top(), x1 - x0, track.height()), theme.SUCCESS.darker(140))
        now = self.clock.now()
        played = time_to_x(now, duration, width)
        painter.fillRect(QRectF(SIDE_MARGIN, track.top(), played - SIDE_MARGIN, track.height()), theme.ACCENT)
        painter.restore()
        if self.loop_range is not None:
            x0 = time_to_x(self.loop_range[0], duration, width)
            x1 = time_to_x(self.loop_range[1], duration, width)
            painter.fillRect(QRectF(x0, TRACK_Y - 10, x1 - x0, 20), theme.with_alpha(theme.SKY, 46))
            painter.setPen(QPen(theme.SKY, 2))
            for x in (x0, x1):
                painter.drawLine(QPointF(x, TRACK_Y - 10), QPointF(x, TRACK_Y + 10))
        elif self.loop_start is not None:
            x = time_to_x(self.loop_start, duration, width)
            painter.setPen(QPen(theme.SKY, 2))
            painter.drawLine(QPointF(x, TRACK_Y - 10), QPointF(x, TRACK_Y + 10))
        self._paint_downbeats(painter, duration, width)
        painter.setFont(self._font)
        self._paint_markers(painter, duration, width)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.TEXT)
        radius = THUMB_RADIUS if is_hot else THUMB_RADIUS - 2
        painter.drawEllipse(QPointF(played, TRACK_Y), radius, radius)
        if self.hover_x is not None:
            self._paint_hover(painter, duration, width)
        painter.end()

    def _paint_downbeats(self, painter: QPainter, duration: float, width: float) -> None:
        painter.setPen(QPen(DOWNBEAT_COLOR, 1))
        for downbeat in self.markers.downbeats:
            x = time_to_x(downbeat.time, duration, width)
            painter.drawLine(QPointF(x, TRACK_Y + 5), QPointF(x, TRACK_Y + 10))

    def _paint_markers(self, painter: QPainter, duration: float, width: float) -> None:
        last_label_right = -1e9
        metrics = QFontMetrics(self._font)
        for marker in self.markers.markers:
            x = time_to_x(marker.time, duration, width)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.ACCENT)
            painter.drawRoundedRect(QRectF(x - 1, TRACK_Y - 12, 2, 8), 1, 1)
            painter.drawEllipse(QPointF(x, TRACK_Y - 14), 3, 3)
            label = marker.label[:22]
            if label and x > last_label_right + 8 and self.hover_x is None:
                painter.setPen(theme.TEXT_MUTED)
                painter.drawText(QPointF(x + 6, TRACK_Y - 10), label)
                last_label_right = x + 6 + metrics.horizontalAdvance(label)

    def _paint_hover(self, painter: QPainter, duration: float, width: float) -> None:
        seconds = self._target_time(self.hover_x)
        text = format_time(seconds)
        label = next((marker.label for marker in self.markers.markers
                      if abs(marker.time - seconds) < 1e-6 and marker.label), "")
        if label:
            text = f"{text}  {label[:28]}"
        painter.setFont(self._time_font)
        metrics = QFontMetrics(self._time_font)
        bubble_width = metrics.horizontalAdvance(text) + 16
        x = max(2.0, min(width - bubble_width - 2, self.hover_x - bubble_width / 2))
        bubble = QRectF(x, 2, bubble_width, 20)
        painter.setPen(QPen(theme.BORDER_STRONG, 1))
        painter.setBrush(theme.SURFACE_RAISED)
        painter.drawRoundedRect(bubble, 6, 6)
        painter.setPen(theme.TEXT)
        painter.drawText(bubble, Qt.AlignmentFlag.AlignCenter, text)
        painter.setPen(QPen(theme.with_alpha(theme.TEXT, 120), 1))
        painter.drawLine(QPointF(self.hover_x, TRACK_Y - 8), QPointF(self.hover_x, TRACK_Y + 8))

    def _target_time(self, x: float) -> float:
        duration, width = self.clock.duration, float(self.width())
        for marker in self.markers.markers:
            if abs(time_to_x(marker.time, duration, width) - x) <= MARKER_SNAP_PIXELS:
                return marker.time
        return x_to_time(x, duration, width)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.clock.duration > 0:
            self.is_dragging = True
            self.seek_requested.emit(self._target_time(event.position().x()))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.hover_x = event.position().x()
        if event.buttons() & Qt.MouseButton.LeftButton and self.clock.duration > 0:
            self.seek_requested.emit(x_to_time(event.position().x(), self.clock.duration, float(self.width())))
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.is_dragging = False
        self.update()

    def leaveEvent(self, event) -> None:
        self.hover_x = None
        self.update()
        super().leaveEvent(event)
