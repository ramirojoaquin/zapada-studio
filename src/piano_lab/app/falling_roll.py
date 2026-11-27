"""Cascada de notas: caen hacia el borde de abajo, donde se apoya el KeyboardWidget con la misma geometría de teclas."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QMouseEvent, QPainter, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import QWidget

from piano_lab.app.clock import PlaybackClock
from piano_lab.app.keyboard import HAND_UNKNOWN, VisualWidget, tr, velocity_strength, visible_hands
from piano_lab.app.note_index import HIGHEST_PITCH, LOWEST_PITCH, is_black_key
from piano_lab.app.view_state import DEFAULT_LOOKAHEAD_SECONDS, clamp_lookahead

LOOKAHEAD_WHEEL_FACTOR = 1.15
SEEK_FRACTION_PER_NOTCH = 0.08
MIN_NOTE_HEIGHT = 3.0
NOTE_RADIUS = 3.5
NOTE_GAP = 1.5
ALPHA_BUCKETS = 16
TOP_FADE_HEIGHT = 56
GLOW_HEIGHT = 20
MIN_MEASURE_LABEL_SPACING = 34


def load_measure_times(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Tiempos y números de compás de score/<fuente>.tempo.json; vacíos si el archivo no existe o no se entiende."""
    if not path.is_file():
        return np.zeros(0), np.zeros(0, dtype=np.int32)
    try:
        measures = json.loads(path.read_text(encoding="utf-8"))["measures"]
        times = np.array([float(measure["time"]) for measure in measures], dtype=np.float64)
        numbers = np.array([int(measure["number"]) for measure in measures], dtype=np.int32)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"No se pudo leer el mapa de tempo {path}: {error}") from error
    order = np.argsort(times, kind="stable")
    return times[order], numbers[order]


class FallingRollWidget(VisualWidget):
    """Notas que caen hacia el teclado; columnas idénticas a las de KeyboardWidget con la misma configuración."""

    lookahead_changed = Signal(float)
    seek_requested = Signal(float)

    def __init__(self, clock: PlaybackClock | None = None, parent: QWidget | None = None) -> None:
        super().__init__(clock, parent)
        self._lookahead = DEFAULT_LOOKAHEAD_SECONDS
        self._measure_times = np.zeros(0)
        self._measure_numbers = np.zeros(0, dtype=np.int32)
        self._background: QPixmap | None = None
        self._background_key: tuple | None = None
        self._brushes: dict[tuple, QBrush] = {}
        self._fade_brush: QBrush | None = None
        self._fade_key: tuple | None = None
        self._label_font = QFont()
        self._label_font.setPixelSize(10)
        self._drag_start_y: float | None = None
        self._drag_start_time = 0.0
        self.setMinimumHeight(120)
        self.setToolTip(tr("Wheel: seek. Ctrl+wheel: change how much of the future is visible. Drag: scrub."))

    def sizeHint(self) -> QSize:
        return QSize(880, 420)

    def set_lookahead(self, seconds: float) -> None:
        clamped = clamp_lookahead(seconds)
        if clamped == self._lookahead:
            return
        self._lookahead = clamped
        self.lookahead_changed.emit(clamped)
        self.update()

    def lookahead(self) -> float:
        return self._lookahead

    def set_measures(self, times: np.ndarray | list[float], numbers: np.ndarray | list[int] | None = None) -> None:
        """Compases a marcar con una línea; sin argumentos útiles (lista vacía) se ocultan."""
        self._measure_times = np.asarray(times, dtype=np.float64)
        count = len(self._measure_times)
        self._measure_numbers = (np.asarray(numbers, dtype=np.int32) if numbers is not None
                                 else np.arange(1, count + 1, dtype=np.int32))
        self.update()

    def set_measures_from_file(self, path: Path) -> None:
        times, numbers = load_measure_times(path)
        self.set_measures(times, numbers)

    def _palette_changed(self) -> None:
        self._brushes.clear()
        self._background = None
        self._fade_brush = None
        super()._palette_changed()

    def _note_brush(self, source: int, hand: int, is_black: bool, strength: float, is_active: bool) -> QBrush:
        bucket = min(ALPHA_BUCKETS - 1, int(strength * ALPHA_BUCKETS))
        key = (source, hand, is_black, bucket, is_active)
        brush = self._brushes.get(key)
        if brush is None:
            base = self._palette.compare if source else self._palette.hand_color(hand)
            color = QColor(base)
            if is_active:
                color = color.lighter(128)
            elif is_black:
                color = color.darker(112)
            alpha = 255 if is_active else round(255 * (0.5 + 0.5 * (bucket + 1) / ALPHA_BUCKETS))
            color.setAlpha(alpha)
            brush = QBrush(color)
            self._brushes[key] = brush
        return brush

    def _background_pixmap(self) -> QPixmap:
        key = (self.width(), self.height(), self.devicePixelRatioF(), self._geometry_version)
        if self._background is not None and self._background_key == key:
            return self._background
        palette = self._palette
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(palette.background)
        painter = QPainter(pixmap)
        geometry = self.key_geometry()
        height = float(self.height())
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            rect = geometry.key(pitch)
            if rect.is_black and rect.width > 0:
                painter.fillRect(QRectF(rect.x, 0, rect.width, height), palette.lane_black)
        painter.setPen(QPen(palette.guide, 1))
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            if pitch % 12 == 0 and geometry.is_visible(pitch):
                x = round(geometry.edge_position(pitch, "left")) + 0.5
                painter.drawLine(QPointF(x, 0), QPointF(x, height))
        painter.end()
        self._background = pixmap
        self._background_key = key
        return pixmap

    def _top_fade(self) -> QBrush:
        key = (self._palette.background.rgba(), min(TOP_FADE_HEIGHT, self.height() // 4))
        if self._fade_brush is None or self._fade_key != key:
            fade_height = float(key[1])
            gradient = QLinearGradient(0, 0, 0, fade_height)
            opaque = QColor(self._palette.background)
            clear = QColor(opaque)
            clear.setAlpha(0)
            gradient.setColorAt(0, opaque)
            gradient.setColorAt(1, clear)
            self._fade_brush = QBrush(gradient)
            self._fade_key = key
        return self._fade_brush

    def time_to_y(self, seconds: float, now: float) -> float:
        height = self.height()
        return height - (seconds - now) * height / self._lookahead

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._background_pixmap())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipRect(self.rect())
        now = self.current_time()
        self._paint_measures(painter, now)
        if self._second_index is not None and len(self._second_index) > 0:
            self._paint_notes(painter, self._index, now, 0, True)
            self._paint_notes(painter, self._second_index, now, 1, True)
        else:
            self._paint_notes(painter, self._index, now, 0, False)
        fade_height = min(TOP_FADE_HEIGHT, self.height() // 4)
        painter.fillRect(QRectF(0, 0, self.width(), fade_height), self._top_fade())
        painter.fillRect(QRectF(0, self.height() - 1, self.width(), 1), QColor(255, 255, 255, 34))
        painter.end()

    def _paint_measures(self, painter: QPainter, now: float) -> None:
        times = self._measure_times
        if len(times) == 0:
            return
        first = int(np.searchsorted(times, now, side="left"))
        last = int(np.searchsorted(times, now + self._lookahead, side="right"))
        height = self.height()
        spacing = height / self._lookahead * self._typical_measure_seconds(first, last)
        has_labels = spacing >= MIN_MEASURE_LABEL_SPACING
        painter.setPen(QPen(self._palette.measure_line, 1))
        painter.setFont(self._label_font)
        for position in range(first, last):
            y = round(self.time_to_y(float(times[position]), now)) + 0.5
            painter.drawLine(QPointF(0, y), QPointF(self.width(), y))
        if has_labels:
            painter.setPen(self._palette.text_muted)
            for position in range(first, last):
                y = self.time_to_y(float(times[position]), now)
                painter.drawText(QPointF(5, y - 3), str(int(self._measure_numbers[position])))

    def _typical_measure_seconds(self, first: int, last: int) -> float:
        if last - first >= 2:
            return float(self._measure_times[last - 1] - self._measure_times[first]) / (last - first - 1)
        return 2.0

    def _paint_notes(self, painter: QPainter, index, now: float, source: int, is_split: bool) -> None:
        if index is None or len(index) == 0:
            return
        visible = index.visible(now, now + self._lookahead)
        hands = visible_hands(visible)
        geometry = self.key_geometry()
        keys = geometry.keys()
        height = float(self.height())
        pixels_per_second = height / self._lookahead
        painter.setPen(Qt.PenStyle.NoPen)
        active: list[tuple[float, float, int]] = []
        for position, (start, end, pitch, velocity) in enumerate(zip(
            visible.starts.tolist(), visible.ends.tolist(), visible.pitches.tolist(), visible.velocities.tolist()
        )):
            key = keys[pitch - LOWEST_PITCH]
            if key.width <= 0:
                continue
            bottom = min(height, height - (start - now) * pixels_per_second - NOTE_GAP)
            top = height - (end - now) * pixels_per_second
            if bottom - top < MIN_NOTE_HEIGHT:
                top = bottom - MIN_NOTE_HEIGHT
            left, width = key.x + 1.0, key.width - 2.0
            if is_split:
                width = max(1.0, width / 2)
                left += width * source
            if width < 1.0:
                continue
            is_active = start <= now
            hand = hands[position] if hands else HAND_UNKNOWN
            painter.setBrush(self._note_brush(source, hand, key.is_black, velocity_strength(velocity), is_active))
            radius = min(NOTE_RADIUS, width / 3)
            painter.drawRoundedRect(QRectF(left, top, width, bottom - top), radius, radius)
            if is_active:
                active.append((left, width, hand))
        self._paint_active_glow(painter, active, height, source)

    def _paint_active_glow(self, painter: QPainter, active: list[tuple[float, float, int]], height: float,
                           source: int) -> None:
        for left, width, hand in active:
            color = QColor(self._palette.compare if source else self._palette.hand_color(hand))
            glow = QLinearGradient(0, height - GLOW_HEIGHT, 0, height)
            clear = QColor(color)
            clear.setAlpha(0)
            color.setAlpha(120)
            glow.setColorAt(0, clear)
            glow.setColorAt(1, color)
            painter.setBrush(glow)
            painter.drawRect(QRectF(left - 2.0, height - GLOW_HEIGHT, width + 4.0, GLOW_HEIGHT))

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if not delta:
            return
        notches = delta / 120.0
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_lookahead(self._lookahead * LOOKAHEAD_WHEEL_FACTOR ** -notches)
        else:
            target = self.current_time() + notches * self._lookahead * SEEK_FRACTION_PER_NOTCH
            self.seek_requested.emit(max(0.0, target))
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_y = event.position().y()
            self._drag_start_time = self.current_time()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_start_y is not None:
            moved = event.position().y() - self._drag_start_y
            self.seek_requested.emit(max(0.0, self._drag_start_time + moved * self._lookahead / self.height()))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_y = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
