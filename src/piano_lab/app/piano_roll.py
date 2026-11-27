"""Piano roll horizontal sincronizado con el reproductor: teclado de 88 teclas, notas, espectrograma y zoom."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from piano_lab.app import theme
from piano_lab.app.clock import PlaybackClock
from piano_lab.app.keyboard import HAND_LEFT, HAND_RIGHT, visible_hands
from piano_lab.app.note_index import HIGHEST_PITCH, KEY_COUNT, LOWEST_PITCH, NoteIndex, is_black_key
from piano_lab.app.spectrogram import SpectrogramTiles

KEYBOARD_WIDTH = 62
HEADER_HEIGHT = 18
PLAYHEAD_FRACTION = 0.22
MIN_WINDOW_SECONDS = 1.5
MAX_WINDOW_SECONDS = 60.0
DEFAULT_WINDOW_SECONDS = 8.0
UNKNOWN_VELOCITY_ALPHA = 215
MIN_ALPHA = 70
MAX_ALPHA = 255
ZOOM_FACTOR = 1.2


@dataclass
class RollLayer:
    """Una fuente de notas dibujada con su color."""

    name: str
    index: NoteIndex
    color: QColor
    is_hand_colored: bool = False


def velocity_to_alpha(velocity: int) -> int:
    """Velocidad MIDI (1 a 127) a opacidad; 0 es desconocida (fuente de video) y va con opacidad fija."""
    if velocity <= 0:
        return UNKNOWN_VELOCITY_ALPHA
    return int(MIN_ALPHA + (MAX_ALPHA - MIN_ALPHA) * min(velocity, 127) / 127)


def note_color(layer_color: QColor, hand: int | None) -> QColor:
    """Color de una nota: el de su mano si se conoce (derecha ámbar, izquierda celeste), si no el de la capa."""
    if hand == HAND_RIGHT:
        return theme.RIGHT_HAND
    if hand == HAND_LEFT:
        return theme.LEFT_HAND
    return layer_color


def window_bounds(now: float, window_seconds: float) -> tuple[float, float]:
    """Intervalo de tiempo visible con el cabezal fijo a PLAYHEAD_FRACTION del ancho."""
    start = now - window_seconds * PLAYHEAD_FRACTION
    return start, start + window_seconds


def format_time(seconds: float) -> str:
    total = max(0, int(seconds))
    return f"{total // 60}:{total % 60:02d}"


class PianoRollWidget(QWidget):
    seek_requested = Signal(float)
    window_changed = Signal(float)

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clock = clock
        self.layers: list[RollLayer] = []
        self.window_seconds = DEFAULT_WINDOW_SECONDS
        self.spectrogram: SpectrogramTiles | None = None
        self.is_spectrogram_visible = False
        self.spectrogram_opacity = 0.75
        self.marker_times: list[float] = []
        self.loop_range: tuple[float, float] | None = None
        self.setMinimumHeight(160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._label_font = QFont()
        self._label_font.setPixelSize(10)

    def set_layers(self, layers: list[RollLayer]) -> None:
        self.layers = layers
        self.update()

    def set_spectrogram(self, tiles: SpectrogramTiles | None) -> None:
        self.spectrogram = tiles
        self.update()

    def set_spectrogram_visible(self, is_visible: bool) -> None:
        self.is_spectrogram_visible = is_visible
        self.update()

    def set_markers(self, times: list[float]) -> None:
        self.marker_times = times
        self.update()

    def set_loop_range(self, loop_range: tuple[float, float] | None) -> None:
        self.loop_range = loop_range
        self.update()

    def set_window_seconds(self, seconds: float) -> None:
        self.window_seconds = max(MIN_WINDOW_SECONDS, min(MAX_WINDOW_SECONDS, seconds))
        self.window_changed.emit(self.window_seconds)
        self.update()

    def zoom(self, steps: int) -> None:
        self.set_window_seconds(self.window_seconds * (ZOOM_FACTOR ** -steps))

    def plot_rect(self) -> QRectF:
        return QRectF(KEYBOARD_WIDTH, HEADER_HEIGHT, max(1, self.width() - KEYBOARD_WIDTH),
                      max(1, self.height() - HEADER_HEIGHT))

    def time_at_x(self, x: float) -> float:
        plot = self.plot_rect()
        start, end = window_bounds(self.clock.now(), self.window_seconds)
        return start + (x - plot.left()) / plot.width() * (end - start)

    def _row_top(self, pitch: int, plot: QRectF) -> float:
        return plot.top() + (HIGHEST_PITCH - pitch) * plot.height() / KEY_COUNT

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        now = self.clock.now()
        plot = self.plot_rect()
        start, end = window_bounds(now, self.window_seconds)
        seconds_to_x = plot.width() / (end - start)
        row_height = plot.height() / KEY_COUNT
        painter.fillRect(self.rect(), theme.BACKGROUND)
        self._paint_rows(painter, plot, row_height)
        if self.is_spectrogram_visible and self.spectrogram is not None:
            painter.setOpacity(self.spectrogram_opacity)
            painter.setClipRect(plot)
            self.spectrogram.draw(painter, plot, start, end)
            painter.setClipping(False)
            painter.setOpacity(1.0)
        painter.setClipRect(plot)
        self._paint_grid_and_ranges(painter, plot, start, end, seconds_to_x)
        for layer in self.layers:
            self._paint_notes(painter, layer, plot, start, end, seconds_to_x, row_height)
        painter.setClipping(False)
        self._paint_header(painter, plot, start, end, seconds_to_x)
        self._paint_keyboard(painter, plot, row_height, now)
        playhead_x = plot.left() + (now - start) * seconds_to_x
        painter.setPen(QPen(theme.DANGER, 2))
        painter.drawLine(QPointF(playhead_x, plot.top()), QPointF(playhead_x, plot.bottom()))
        painter.end()

    def _paint_rows(self, painter: QPainter, plot: QRectF, row_height: float) -> None:
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            color = theme.ROLL_BLACK_ROW if is_black_key(pitch) else theme.ROLL_WHITE_ROW
            painter.fillRect(QRectF(plot.left(), self._row_top(pitch, plot), plot.width(), row_height), color)
            if pitch % 12 == 0:
                painter.setPen(QPen(theme.ROLL_OCTAVE_LINE, 1))
                y = self._row_top(pitch, plot) + row_height
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

    def _paint_grid_and_ranges(self, painter: QPainter, plot: QRectF, start: float, end: float,
                               seconds_to_x: float) -> None:
        if self.loop_range is not None:
            loop_start, loop_end = self.loop_range
            x0 = plot.left() + (loop_start - start) * seconds_to_x
            x1 = plot.left() + (loop_end - start) * seconds_to_x
            painter.fillRect(QRectF(x0, plot.top(), x1 - x0, plot.height()), theme.LOOP_FILL)
            painter.setPen(QPen(theme.ACCENT, 1))
            painter.drawLine(QPointF(x0, plot.top()), QPointF(x0, plot.bottom()))
            painter.drawLine(QPointF(x1, plot.top()), QPointF(x1, plot.bottom()))
        step = 1.0 if self.window_seconds <= 15 else (5.0 if self.window_seconds <= 40 else 10.0)
        second = int(start // step) * step
        painter.setPen(QPen(theme.ROLL_GRID, 1))
        while second <= end:
            x = plot.left() + (second - start) * seconds_to_x
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            second += step
        painter.setPen(QPen(theme.ACCENT_WARM, 1, Qt.PenStyle.DashLine))
        for marker_time in self.marker_times:
            if start <= marker_time <= end:
                x = plot.left() + (marker_time - start) * seconds_to_x
                painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

    def _paint_notes(self, painter: QPainter, layer: RollLayer, plot: QRectF, start: float, end: float,
                     seconds_to_x: float, row_height: float) -> None:
        visible = layer.index.visible(start, end)
        hands = visible_hands(visible) if layer.is_hand_colored else None
        height = max(1.0, row_height - 1.0)
        for position, (note_start, note_end, pitch, velocity) in enumerate(zip(
            visible.starts.tolist(), visible.ends.tolist(), visible.pitches.tolist(), visible.velocities.tolist()
        )):
            base = note_color(layer.color, hands[position] if hands else None)
            color = QColor(base.red(), base.green(), base.blue(), velocity_to_alpha(velocity))
            x0 = plot.left() + (note_start - start) * seconds_to_x
            width = max(2.0, (note_end - note_start) * seconds_to_x - 1.0)
            painter.fillRect(QRectF(x0, self._row_top(pitch, plot) + 0.5, width, height), color)

    def _paint_header(self, painter: QPainter, plot: QRectF, start: float, end: float, seconds_to_x: float) -> None:
        painter.fillRect(QRectF(0, 0, self.width(), HEADER_HEIGHT), theme.SURFACE)
        painter.setFont(self._label_font)
        painter.setPen(theme.TEXT_MUTED)
        step = 1.0 if self.window_seconds <= 15 else (5.0 if self.window_seconds <= 40 else 10.0)
        label_step = 2.0 if step == 1.0 and self.window_seconds > 8 else step
        second = int(start // label_step) * label_step
        while second <= end:
            if second >= 0:
                x = plot.left() + (second - start) * seconds_to_x
                painter.drawText(QPointF(x + 3, HEADER_HEIGHT - 5), format_time(second))
            second += label_step
        # Las fuentes van sobre la columna del teclado, donde no hay etiquetas de tiempo.
        names = " + ".join(layer.name for layer in self.layers)
        if names:
            painter.fillRect(QRectF(0, 0, KEYBOARD_WIDTH, HEADER_HEIGHT), theme.SURFACE)
            painter.setPen(theme.TEXT)
            label_rect = QRectF(4, 0, KEYBOARD_WIDTH - 6, HEADER_HEIGHT)
            elided = painter.fontMetrics().elidedText(names, Qt.TextElideMode.ElideRight, int(label_rect.width()))
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

    def _paint_keyboard(self, painter: QPainter, plot: QRectF, row_height: float, now: float) -> None:
        sounding = [(layer, layer.index.sounding_pitches(now)) for layer in self.layers]
        painter.save()
        painter.setClipRect(QRectF(0, plot.top(), KEYBOARD_WIDTH + 1, plot.height()))
        painter.setFont(self._label_font)
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            top = self._row_top(pitch, plot)
            is_black = is_black_key(pitch)
            key_width = KEYBOARD_WIDTH * (0.62 if is_black else 1.0)
            painter.fillRect(QRectF(0, top, KEYBOARD_WIDTH, row_height), theme.KEY_WHITE_SHADE)
            painter.fillRect(QRectF(0, top, key_width, row_height), theme.KEY_BLACK if is_black else theme.KEY_WHITE)
            active = [layer.color for layer, pitches in sounding if pitch in pitches]
            for position, color in enumerate(active):
                share = row_height / len(active)
                painter.fillRect(QRectF(0, top + position * share, KEYBOARD_WIDTH, share), color)
            if pitch % 12 == 0:
                painter.setPen(theme.KEY_LABEL)
                painter.drawText(QPointF(KEYBOARD_WIDTH - 22, top + row_height - 1), f"C{pitch // 12 - 1}")
        painter.setPen(QPen(theme.KEY_LABEL, 1))
        painter.drawLine(QPointF(KEYBOARD_WIDTH, plot.top()), QPointF(KEYBOARD_WIDTH, plot.bottom()))
        painter.restore()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().x() >= KEYBOARD_WIDTH:
            self.seek_requested.emit(max(0.0, self.time_at_x(event.position().x())))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton and event.position().x() >= KEYBOARD_WIDTH:
            self.seek_requested.emit(max(0.0, self.time_at_x(event.position().x())))

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta:
            self.zoom(1 if delta > 0 else -1)
            event.accept()
