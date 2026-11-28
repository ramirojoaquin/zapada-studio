"""Teclado flotante de pantalla completa: un panel translúcido con un piano propio que solo enciende teclas,
separado del teclado del video (las manos quedan a la vista). Se arrastra desde cualquier parte, se
redimensiona desde bordes y esquinas (hasta el borde mismo de la pantalla), se imanta a los bordes y al centro,
y guarda su lugar como fracciones de la pantalla. Con "alinear con el video" ocupa todo el ancho y sus teclas
quedan justo sobre las del video."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QMenu, QWidget

from piano_lab.app import theme
from piano_lab.app.clock import PlaybackClock
from piano_lab.app.controls import IconButton
from piano_lab.app.keyboard import KeyboardWidget, VisualPalette
from piano_lab.app.live_text import bind_text, bind_tooltip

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
    """Alto con teclas de proporción real (88 teclas) más la cabecera del panel."""
    return max(0.0, width) / WHITE_KEYS * WHITE_KEY_LENGTH_RATIO + HANDLE_HEIGHT


def default_rect(area_width: float, area_height: float, keyboard_top: float | None,
                 is_full_width: bool = False) -> PanelRect:
    """Centrado, al 60 % del ancho (todo el ancho si va alineado), apoyado justo arriba del teclado del video
    (lejos de las manos)."""
    width = max(MIN_WIDTH, area_width * (1.0 if is_full_width else DEFAULT_WIDTH_RATIO))
    height = natural_height(width)
    if keyboard_top is None:
        y = area_height * 0.08
    else:
        y = keyboard_top - height - DEFAULT_GAP
    return clamp_rect(PanelRect((area_width - width) / 2, y, width, height), area_width, area_height)


def clamp_rect(rect: PanelRect, area_width: float, area_height: float) -> PanelRect:
    """Tamaño mínimo, proporción razonable de teclas y siempre dentro de la pantalla, borde a borde."""
    width = min(max(MIN_WIDTH, rect.width), max(MIN_WIDTH, area_width))
    height = min(max(MIN_HEIGHT, width * MIN_ASPECT, rect.height), width * MAX_ASPECT)
    height = min(height, max(MIN_HEIGHT, area_height))
    x = min(max(0.0, rect.x), max(0.0, area_width - width))
    y = min(max(0.0, rect.y), max(0.0, area_height - height))
    return PanelRect(x, y, width, height)


def aligned_rect(free: PanelRect, area_width: float, area_height: float) -> PanelRect:
    """Panel alineado con el video: todo el ancho; solo conserva el alto y la altura del lugar libre."""
    return clamp_rect(PanelRect(0.0, free.y, area_width, free.height), area_width, area_height)


def _snap_axis(start: float, size: float, area: float) -> float:
    targets = (0.0, area - size, (area - size) / 2)
    nearest = min(targets, key=lambda target: abs(target - start))
    return nearest if abs(nearest - start) <= SNAP_DISTANCE else start


def snap_rect(rect: PanelRect, area_width: float, area_height: float) -> PanelRect:
    """Imán suave: a menos de SNAP_DISTANCE de un borde o del centro, se pega."""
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
    """Mueve los bordes pedidos ("l", "r", "t", "b") por delta, sin invertir el panel ni sacarlo de la pantalla;
    un borde que llega a menos de SNAP_DISTANCE del borde de la pantalla se pega a él."""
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
    """Panel con un teclado propio sobre el video; su cabecera (asa de arrastre y botones) está siempre a la vista."""

    geometry_committed = Signal(tuple)
    close_requested = Signal()
    reset_requested = Signal()
    align_toggled = Signal(bool)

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
        self.close_button = IconButton("ph.x", lambda: self.tr("Hide the floating keyboard"), size=CONTROL_SIZE, parent=self)
        self.align_button = IconButton("ph.crosshair", "", is_checkable=True, size=CONTROL_SIZE, parent=self)
        self.align_menu = QMenu(self)
        self.align_action = self.align_menu.addAction("")
        bind_text(self.align_action, lambda: self.tr("Align with video keys"))
        self.align_action.setCheckable(True)
        self.reset_button.clicked.connect(self.reset_requested)
        self.close_button.clicked.connect(self.close_requested)
        self.align_button.clicked.connect(self.align_toggled)
        self.align_action.triggered.connect(self.align_toggled)
        self.is_aligned = False
        self.is_align_available = True
        bind_tooltip(self.align_button, self._align_tooltip)
        self.is_hovered = False
        self._drag_edges = ""
        self._drag_origin = QPointF()
        self._drag_rect: PanelRect | None = None

    def panel_rect(self) -> PanelRect:
        return PanelRect(self.x(), self.y(), self.width(), self.height())

    def set_panel_rect(self, rect: PanelRect) -> None:
        self.setGeometry(round(rect.x), round(rect.y), round(rect.width), round(rect.height))

    def area_size(self) -> tuple[float, float]:
        parent = self.parentWidget()
        return (float(parent.width()), float(parent.height())) if parent is not None else (1.0, 1.0)

    def set_aligned(self, is_aligned: bool) -> None:
        """Alineado: las teclas ocupan todo el ancho del panel y calzan con las del video (el panel va de borde a borde)."""
        self.is_aligned = is_aligned
        self.keyboard.set_geometry_mode("aligned" if is_aligned else "full")
        for control in (self.align_button, self.align_action):
            control.setChecked(is_aligned)
        self._layout_children()
        self.update()

    def set_align_available(self, is_available: bool) -> None:
        """Sin calibración del teclado en la obra no hay con qué calzar las teclas: el control queda apagado."""
        self.is_align_available = is_available
        self.align_button.setToolTip(self._align_tooltip())
        for control in (self.align_button, self.align_action):
            control.setEnabled(is_available)

    def _align_tooltip(self) -> str:
        if self.is_align_available:
            return self.tr("Align with video keys")
        return self.tr("Align with video keys (this work has no keyboard calibration)")

    def contextMenuEvent(self, event) -> None:
        self.align_menu.exec(event.globalPos())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_children()

    def _layout_children(self) -> None:
        # Las teclas ocupan todo el ancho y el alto bajo la cabecera, sin márgenes.
        self.keyboard.setGeometry(0, HANDLE_HEIGHT, max(1, self.width()), max(1, self.height() - HANDLE_HEIGHT))
        top = (HANDLE_HEIGHT - CONTROL_SIZE) // 2
        self.close_button.move(self.width() - CONTROLS_MARGIN - CONTROL_SIZE, top)
        self.reset_button.move(self.width() - CONTROLS_MARGIN - 2 * CONTROL_SIZE - 4, top)
        self.align_button.move(self.width() - CONTROLS_MARGIN - 3 * CONTROL_SIZE - 8, top)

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
        """Bordes bajo el puntero ("l", "rb", ...) o "move" en el resto del panel."""
        horizontal = "l" if position.x() < RESIZE_GRIP else "r" if position.x() >= self.width() - RESIZE_GRIP else ""
        if self.is_aligned:
            horizontal = ""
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
        area_width, area_height = self.area_size()
        start = self._drag_rect
        if self._drag_edges == "move":
            moved = PanelRect(start.x + (0.0 if self.is_aligned else delta.x()), start.y + delta.y(), start.width,
                              start.height)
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
        # Solo las esquinas superiores de la cabecera son redondas: las teclas llegan a los bordes sin recorte.
        handle = QPainterPath()
        handle.addRoundedRect(QRectF(0, 0, self.width(), HANDLE_HEIGHT * 2), CORNER_RADIUS, CORNER_RADIUS)
        body = QPainterPath()
        body.addRect(QRectF(0, HANDLE_HEIGHT, self.width(), self.height() - HANDLE_HEIGHT))
        painter.setBrush(background)
        painter.drawPath(handle.united(body))
        painter.setBrush(QColor(255, 255, 255, 190 if self.is_hovered else 140))
        center_x, center_y = self.width() / 2, HANDLE_HEIGHT / 2
        for column in range(-2, 3):
            for row in (-1, 1):
                painter.drawEllipse(QPointF(center_x + column * 6, center_y + row * 2.5), 1.5, 1.5)
