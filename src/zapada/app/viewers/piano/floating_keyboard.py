"""Full screen floating keyboard: a translucent panel with its own piano that only lights keys, apart from the video
keyboard (the hands stay in sight). It is dragged from anywhere, resized from edges and corners (up to the very edge
of the screen), snaps to the edges and the center, and keeps its place as fractions of the screen."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton
from zapada.app.viewers.piano.keyboard import KeyboardWidget, VisualPalette
from zapada.audio.playback_clock import PlaybackClock

DEFAULT_WIDTH_RATIO = 0.6
WHITE_KEYS = 52
WHITE_KEY_LENGTH_RATIO = 6.0
MIN_ASPECT = 0.05
MAX_ASPECT = 0.5
MIN_WIDTH = 280.0
MIN_HEIGHT = 56.0
DEFAULT_GAP = 32.0
SNAP_DISTANCE = 12.0
HANDLE_HEIGHT = 20
CONTROLS_MARGIN = 8
RESIZE_GRIP = 8
CORNER_RADIUS = 12.0
CONTROL_SIZE = 22


@dataclass(frozen=True)
class PanelRect:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height


def natural_height(width: float) -> float:
    """Height with keys of real proportion (88 keys) plus the panel header."""
    return max(0.0, width) / WHITE_KEYS * WHITE_KEY_LENGTH_RATIO + HANDLE_HEIGHT


def default_rect(area_width: float, area_height: float, keyboard_top: float | None) -> PanelRect:
    """Centered, at 60 % of the width (the whole width if aligned), resting just above the video keyboard (away from
    the hands)."""
    width = max(MIN_WIDTH, area_width * DEFAULT_WIDTH_RATIO)
    height = natural_height(width)
    y = area_height * 0.08 if keyboard_top is None else keyboard_top - height - DEFAULT_GAP
    return clamp_rect(PanelRect((area_width - width) / 2, y, width, height), area_width, area_height)


def clamp_rect(rect: PanelRect, area_width: float, area_height: float) -> PanelRect:
    """Minimum size, a reasonable key proportion and always inside the screen, edge to edge."""
    width = min(max(MIN_WIDTH, rect.width), max(MIN_WIDTH, area_width))
    height = min(max(MIN_HEIGHT, width * MIN_ASPECT, rect.height), width * MAX_ASPECT)
    height = min(height, max(MIN_HEIGHT, area_height))
    x = min(max(0.0, rect.x), max(0.0, area_width - width))
    y = min(max(0.0, rect.y), max(0.0, area_height - height))
    return PanelRect(x, y, width, height)


def _snap_axis(start: float, size: float, area: float) -> float:
    targets = (0.0, area - size, (area - size) / 2)
    nearest = min(targets, key=lambda target: abs(target - start))
    return nearest if abs(nearest - start) <= SNAP_DISTANCE else start


def snap_rect(rect: PanelRect, area_width: float, area_height: float) -> PanelRect:
    """Soft snap: closer than SNAP_DISTANCE to an edge or the center, it sticks."""
    return PanelRect(_snap_axis(rect.x, rect.width, area_width), _snap_axis(rect.y, rect.height, area_height),
                     rect.width, rect.height)


def normalize_rect(rect: PanelRect, area_width: float, area_height: float) -> tuple[float, float, float, float]:
    return (rect.x / area_width, rect.y / area_height, rect.width / area_width, rect.height / area_height)


def denormalize_rect(values: tuple[float, float, float, float], area_width: float, area_height: float) -> PanelRect:
    x, y, width, height = values
    return clamp_rect(PanelRect(x * area_width, y * area_height, width * area_width, height * area_height),
                      area_width, area_height)


def _snap_edge(value: float, limit: float) -> float:
    return limit if abs(value - limit) <= SNAP_DISTANCE else value


def resize_rect(rect: PanelRect, edges: str, delta: QPointF, area_width: float, area_height: float) -> PanelRect:
    """Moves the asked edges ("l", "r", "t", "b") by delta, without flipping the panel or taking it off the screen;
    an edge closer than SNAP_DISTANCE to the screen edge sticks to it."""
    left, top, right, bottom = rect.x, rect.y, rect.right, rect.bottom
    if "l" in edges:
        left = min(max(0.0, _snap_edge(left + delta.x(), 0.0)), right - MIN_WIDTH)
    if "r" in edges:
        right = max(min(area_width, _snap_edge(right + delta.x(), area_width)), left + MIN_WIDTH)
    if "t" in edges:
        top = min(max(0.0, _snap_edge(top + delta.y(), 0.0)), bottom - MIN_HEIGHT)
    if "b" in edges:
        bottom = max(min(area_height, _snap_edge(bottom + delta.y(), area_height)), top + MIN_HEIGHT)
    return PanelRect(left, top, right - left, bottom - top)


EDGE_CURSORS = {
    "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
    "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
    "lt": Qt.CursorShape.SizeFDiagCursor, "rb": Qt.CursorShape.SizeFDiagCursor,
    "rt": Qt.CursorShape.SizeBDiagCursor, "lb": Qt.CursorShape.SizeBDiagCursor,
}


class FloatingKeyboard(QWidget):
    """Panel with its own keyboard over the video; its header (drag handle and buttons) is always in sight."""

    geometry_committed = Signal(tuple)
    close_requested = Signal()
    reset_requested = Signal()

    def __init__(self, clock: PlaybackClock, palette: VisualPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.keyboard = KeyboardWidget(clock, self)
        self.keyboard.set_palette(palette)
        self.keyboard.set_geometry_mode("full")
        self.keyboard.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.reset_button = IconButton("ph.arrow-counter-clockwise", lambda: self.tr("Reset position and size"),
                                       size=CONTROL_SIZE, parent=self)
        self.close_button = IconButton("ph.x", lambda: self.tr("Hide the floating keyboard"), size=CONTROL_SIZE,
                                       parent=self)
        self.reset_button.clicked.connect(self.reset_requested)
        self.close_button.clicked.connect(self.close_requested)
        self.is_hovered = False
        self._drag_edges = ""
        self._drag_origin = QPointF()
        self._drag_rect: PanelRect | None = None
        # Lowest point the panel may reach (the top of the viewers over the video), None for the whole parent.
        self.area_bottom: float | None = None

    def panel_rect(self) -> PanelRect:
        return PanelRect(self.x(), self.y(), self.width(), self.height())

    def set_panel_rect(self, rect: PanelRect) -> None:
        self.setGeometry(round(rect.x), round(rect.y), round(rect.width), round(rect.height))

    def area_size(self) -> tuple[float, float]:
        parent = self.parentWidget()
        return (float(parent.width()), float(parent.height())) if parent is not None else (1.0, 1.0)

    def drag_area_size(self) -> tuple[float, float]:
        """Where the panel may go: the parent down to `area_bottom`, so it never covers the viewers over the video."""
        area_width, area_height = self.area_size()
        return area_width, area_height if self.area_bottom is None else min(area_height, self.area_bottom)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_children()

    def _layout_children(self) -> None:
        # The keys take the whole width and height under the header, without margins.
        self.keyboard.setGeometry(0, HANDLE_HEIGHT, max(1, self.width()), max(1, self.height() - HANDLE_HEIGHT))
        top = (HANDLE_HEIGHT - CONTROL_SIZE) // 2
        self.close_button.move(self.width() - CONTROLS_MARGIN - CONTROL_SIZE, top)
        self.reset_button.move(self.width() - CONTROLS_MARGIN - 2 * CONTROL_SIZE - 4, top)

    def enterEvent(self, event) -> None:
        self.is_hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if not self._drag_edges:
            self.is_hovered = False
            self.unsetCursor()
            self.update()
        super().leaveEvent(event)

    def edges_at(self, position: QPoint) -> str:
        """Edges under the pointer ("l", "rb", ...) or "move" in the rest of the panel."""
        horizontal = "l" if position.x() < RESIZE_GRIP else "r" if position.x() >= self.width() - RESIZE_GRIP else ""
        vertical = "t" if position.y() < RESIZE_GRIP else "b" if position.y() >= self.height() - RESIZE_GRIP else ""
        return horizontal + vertical or "move"

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self._drag_edges = self.edges_at(event.position().toPoint())
        self._drag_origin = event.globalPosition()
        self._drag_rect = self.panel_rect()
        if self._drag_edges == "move":
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if not self._drag_edges or self._drag_rect is None:
            edges = self.edges_at(event.position().toPoint())
            self.setCursor(EDGE_CURSORS.get(edges, Qt.CursorShape.OpenHandCursor))
            return
        delta = event.globalPosition() - self._drag_origin
        area_width, area_height = self.drag_area_size()
        start = self._drag_rect
        if self._drag_edges == "move":
            moved = PanelRect(start.x + delta.x(), start.y + delta.y(), start.width, start.height)
            rect = clamp_rect(snap_rect(moved, area_width, area_height), area_width, area_height)
        else:
            rect = clamp_rect(resize_rect(start, self._drag_edges, delta, area_width, area_height), area_width,
                              area_height)
        self.set_panel_rect(rect)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._drag_edges:
            super().mouseReleaseEvent(event)
            return
        self._drag_edges = ""
        self._drag_rect = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        area_width, area_height = self.area_size()
        self.geometry_committed.emit(normalize_rect(self.panel_rect(), area_width, area_height))
        event.accept()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        background = QColor(theme.BACKGROUND)
        background.setAlpha(205 if self.is_hovered else 165)
        painter.setPen(Qt.PenStyle.NoPen)
        # Only the top corners of the header are round: the keys reach the edges without clipping.
        handle = QPainterPath()
        handle.addRoundedRect(QRectF(0, 0, self.width(), HANDLE_HEIGHT * 2), CORNER_RADIUS, CORNER_RADIUS)
        body = QPainterPath()
        body.addRect(QRectF(0, HANDLE_HEIGHT, self.width(), self.height() - HANDLE_HEIGHT))
        painter.setBrush(background)
        painter.drawPath(handle.united(body))
        painter.setBrush(theme.with_alpha(theme.TEXT, 190 if self.is_hovered else 140))
        center_x, center_y = self.width() / 2, HANDLE_HEIGHT / 2
        for column in range(-2, 3):
            for row in (-1, 1):
                painter.drawEllipse(QPointF(center_x + column * 6, center_y + row * 2.5), 1.5, 1.5)
