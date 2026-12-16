"""The QGraphics pieces of the score viewer: the SVG pages painted by cached tiles, the overlay of the sounding
notes, the names of the staves, the handles of the sync anchors and the view that drags, clicks and zooms."""
from __future__ import annotations

import math
from collections import OrderedDict
from collections.abc import Sequence

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QFontMetricsF, QPainter, QPen, QPixmap, QWheelEvent
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QGraphicsItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView, QWidget

from zapada.app.ui import theme
from zapada.app.ui.layout_direction import keep_left_to_right
from zapada.app.ui.live_text import translate

TILE_PIXELS = 768
# The staff names are laid out at this font size and scaled to the page, so they grow and shrink with the score.
NAME_FONT_PIXELS = 100
MAX_CACHED_TILES = 48
CLICK_TOLERANCE_PIXELS = 4


class SvgTileItem(QGraphicsItem):
    """An SVG page painted by on screen tiles of TILE_PIXELS, kept while the scale does not change."""

    def __init__(self, renderer: QSvgRenderer, width: float, height: float) -> None:
        super().__init__()
        self.renderer = renderer
        self.size = (width, height)
        self._scale = 0.0
        self._tiles: OrderedDict[tuple[int, int], QPixmap] = OrderedDict()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, *self.size)

    def paint(self, painter: QPainter, option, _widget=None) -> None:
        scale = painter.deviceTransform().m11()
        if not math.isclose(scale, self._scale, rel_tol=1e-6):
            self._scale = scale
            self._tiles.clear()
        exposed = option.exposedRect.intersected(self.boundingRect())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        tile_units = TILE_PIXELS / scale
        for column in range(int(exposed.left() // tile_units), int(exposed.right() // tile_units) + 1):
            for row in range(int(exposed.top() // tile_units), int(exposed.bottom() // tile_units) + 1):
                pixmap = self._tile(column, row)
                painter.drawPixmap(QRectF(column * tile_units, row * tile_units, tile_units, tile_units), pixmap,
                                   QRectF(pixmap.rect()))

    def _tile(self, column: int, row: int) -> QPixmap:
        key = (column, row)
        pixmap = self._tiles.get(key)
        if pixmap is not None:
            self._tiles.move_to_end(key)
            return pixmap
        pixmap = QPixmap(TILE_PIXELS, TILE_PIXELS)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(-column * TILE_PIXELS, -row * TILE_PIXELS)
        painter.scale(self._scale, self._scale)
        self.renderer.render(painter, self.boundingRect())
        painter.end()
        self._tiles[key] = pixmap
        if len(self._tiles) > MAX_CACHED_TILES:
            self._tiles.popitem(last=False)
        return pixmap


class StaffNamesItem(QGraphicsItem):
    """The names of the staves of a system, as a printed score writes them: each one right-aligned before its staff
    (`names` with the y of each staff's middle, in page units), `size` units high and cut with an ellipsis where it
    does not fit in `room`. The item's x is the right edge of the names. With a `backing` rectangle (item units) it is
    painted over the notes under it: the column that stays at the left edge of the strip."""

    def __init__(self, names: Sequence[tuple[str, float]], size: float, room: float,
                 backing: QRectF | None = None) -> None:
        super().__init__()
        self.names = tuple(names)
        self.room = room
        self.backing = backing
        self._scale = size / NAME_FONT_PIXELS
        self._font = theme.ui_font(NAME_FONT_PIXELS)
        metrics = QFontMetricsF(self._font)
        self.shown_names = tuple(metrics.elidedText(name, Qt.TextElideMode.ElideRight, room / self._scale)
                                 for name, _ in self.names)
        self._text_height = metrics.height() * self._scale
        ys = [y for _, y in self.names] or [0.0]
        self._bounds = QRectF(-room, min(ys) - self._text_height, room, max(ys) - min(ys) + 2 * self._text_height)
        if backing is not None:
            self._bounds = self._bounds.united(backing)

    @staticmethod
    def text_width(text: str, size: float) -> float:
        """The width of a name `size` units high, in the same units."""
        return QFontMetricsF(theme.ui_font(NAME_FONT_PIXELS)).horizontalAdvance(text) * size / NAME_FONT_PIXELS

    def boundingRect(self) -> QRectF:
        return self._bounds

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        if self.backing is not None:
            painter.fillRect(self.backing, theme.SURFACE)
            painter.setPen(QPen(theme.BORDER, 0))
            painter.drawLine(self.backing.topRight(), self.backing.bottomRight())
        painter.setFont(self._font)
        painter.setPen(theme.TEXT_MUTED)
        for text, (_, y) in zip(self.shown_names, self.names, strict=True):
            painter.save()
            painter.translate(0.0, y)
            painter.scale(self._scale, self._scale)
            box = QRectF(-self.room / self._scale, -NAME_FONT_PIXELS, self.room / self._scale, 2 * NAME_FONT_PIXELS)
            painter.drawText(box, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
            painter.restore()


class OverlaySvgItem(QGraphicsItem):
    """An SVG with few elements drawn as a vector over the page; it only paints what is visible."""

    def __init__(self, renderer: QSvgRenderer, width: float, height: float) -> None:
        super().__init__()
        self.renderer = renderer
        self.size = (width, height)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, *self.size)

    def paint(self, painter: QPainter, option, _widget=None) -> None:
        painter.setClipRect(option.exposedRect)
        self.renderer.render(painter, self.boundingRect())


class AnchorHandle(QGraphicsRectItem):
    """The handle of a sync anchor: a vertical bar at the start of its measure dragged from side to side."""

    def __init__(self, measure: int, rect: QRectF, is_manual: bool) -> None:
        super().__init__(rect)
        self.measure = measure
        color = theme.ACCENT if is_manual else theme.with_alpha(theme.ACCENT, 140)
        self.setBrush(QBrush(color))
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.setZValue(2.5)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setToolTip(translate("ScoreView", "Drag to move this measure's start. Right-click to remove it."))


class ScoreGraphicsView(QGraphicsView):
    """View dragged with the mouse; a click without a drag is reported in scene coordinates. The anchor handles are
    dragged with the left button (`handle_dropped` with what moved) and removed with the right one."""

    clicked = Signal(QPointF)
    zoom_requested = Signal(int)
    handle_dropped = Signal(int, float)  # measure, horizontal offset in scene units
    handle_removed = Signal(int)

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        keep_left_to_right(self)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setBackgroundBrush(QBrush(theme.BACKGROUND))
        self.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self._press: QPoint | None = None
        self._dragged: AnchorHandle | None = None
        self._drag_origin = 0.0

    def _handle_at(self, position: QPoint) -> AnchorHandle | None:
        return next((item for item in self.items(position) if isinstance(item, AnchorHandle)), None)

    def mousePressEvent(self, event) -> None:
        handle = self._handle_at(event.position().toPoint())
        if handle is not None and event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._press = None
            if event.button() == Qt.MouseButton.RightButton:
                self.handle_removed.emit(handle.measure)
            else:
                self._dragged = handle
                self._drag_origin = self.mapToScene(event.position().toPoint()).x()
            event.accept()
            return
        self._press = event.position().toPoint() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragged is not None:
            self._dragged.setX(self.mapToScene(event.position().toPoint()).x() - self._drag_origin)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragged is not None and event.button() == Qt.MouseButton.LeftButton:
            handle, self._dragged = self._dragged, None
            delta = self.mapToScene(event.position().toPoint()).x() - self._drag_origin
            handle.setX(0.0)
            self.handle_dropped.emit(handle.measure, delta)
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if self._press is not None and event.button() == Qt.MouseButton.LeftButton:
            moved = (event.position().toPoint() - self._press).manhattanLength()
            if moved <= CLICK_TOLERANCE_PIXELS:
                self.clicked.emit(self.mapToScene(event.position().toPoint()))
        self._press = None

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_requested.emit(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)
