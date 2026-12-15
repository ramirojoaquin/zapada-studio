"""The handle every resizable boundary of the app uses: between the video and the viewers, between 2 viewers and
between the parts of a viewer. The look and the behavior live here once: a thin line with a grip that lights up with
the accent color under the mouse, a resize cursor and a double click that asks to go back to the default proportion.

`SplitterHandle` (inside a `ThemedSplitter`) and `ResizeHandle` (a free overlay for the boundaries a viewer draws
itself, where there is no splitter) share `paint_grip`, the cursor and the double click."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QEnterEvent, QMouseEvent, QPainter
from PySide6.QtWidgets import QSplitter, QSplitterHandle, QWidget

from zapada.app.ui import theme

HANDLE_THICKNESS = 6
# The grip: a short rounded bar across the boundary.
GRIP_LENGTH = 44.0
GRIP_THICKNESS = 4.0


def resize_cursor(orientation: Qt.Orientation) -> Qt.CursorShape:
    """The cursor of a handle: it moves along the axis of the drag (the handle of a vertical splitter, up and down)."""
    if orientation == Qt.Orientation.Vertical:
        return Qt.CursorShape.SplitVCursor
    return Qt.CursorShape.SplitHCursor


def paint_grip(painter: QPainter, rect: QRectF, orientation: Qt.Orientation, is_hot: bool) -> None:
    """Draws a handle in `rect`: its center line and the grip; both take the accent color when hot (hover or drag)."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(theme.ACCENT_SOFT if is_hot else theme.BACKGROUND)
    painter.drawRect(rect)
    center = rect.center()
    if orientation == Qt.Orientation.Vertical:
        line = QRectF(rect.left(), center.y() - 0.5, rect.width(), 1.0)
        grip = QRectF(center.x() - GRIP_LENGTH / 2, center.y() - GRIP_THICKNESS / 2, GRIP_LENGTH, GRIP_THICKNESS)
    else:
        line = QRectF(center.x() - 0.5, rect.top(), 1.0, rect.height())
        grip = QRectF(center.x() - GRIP_THICKNESS / 2, center.y() - GRIP_LENGTH / 2, GRIP_THICKNESS, GRIP_LENGTH)
    painter.setBrush(theme.ACCENT if is_hot else theme.BORDER_STRONG)
    painter.drawRect(line)
    painter.setBrush(theme.ACCENT if is_hot else theme.TEXT_MUTED)
    painter.drawRoundedRect(grip, GRIP_THICKNESS / 2, GRIP_THICKNESS / 2)


class SplitterHandle(QSplitterHandle):
    """The handle of a `ThemedSplitter`: drawn with `paint_grip`; a double click asks the splitter to reset."""

    def __init__(self, orientation: Qt.Orientation, parent: QSplitter) -> None:
        super().__init__(orientation, parent)
        self.setCursor(resize_cursor(orientation))
        self.setMouseTracking(True)
        self.is_hovered = False
        self.is_dragged = False

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        paint_grip(painter, QRectF(self.rect()), self.orientation(), self.is_hovered or self.is_dragged)

    def enterEvent(self, event: QEnterEvent) -> None:
        self.is_hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.is_hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.is_dragged = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.is_dragged = False
        self.update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            splitter = self.splitter()
            if isinstance(splitter, ThemedSplitter):
                splitter.handle_reset_requested.emit(splitter.indexOf(self))
        super().mouseDoubleClickEvent(event)


class ThemedSplitter(QSplitter):
    """A splitter with the app's handle. `handle_reset_requested(index)` is a double click on the handle before the
    widget at `index` (the same index `handle()` takes)."""

    handle_reset_requested = Signal(int)

    def __init__(self, orientation: Qt.Orientation, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(HANDLE_THICKNESS)

    def createHandle(self) -> QSplitterHandle:
        return SplitterHandle(self.orientation(), self)

    def reset_sizes(self, shares: tuple[float, ...], reference: int = 1000) -> None:
        """Sets the sizes to the given shares of the current total (or of `reference` before the splitter has a size,
        which Qt scales when it is shown)."""
        total = sum(self.sizes()) or reference
        self.setSizes([round(total * share) for share in shares])


class ResizeHandle(QWidget):
    """A handle over a viewer that draws its parts itself. It follows the mouse while pressed and asks for the
    position (in its parent's coordinates, along its axis) through `position_requested`; the owner clamps it and
    moves the handle. `released` ends the drag and `reset_requested` is the double click."""

    position_requested = Signal(float)
    released = Signal()
    reset_requested = Signal()

    def __init__(self, orientation: Qt.Orientation, parent: QWidget) -> None:
        super().__init__(parent)
        self.orientation = orientation
        self.is_hovered = False
        self.is_dragged = False
        self._press_offset = 0.0
        self.setCursor(resize_cursor(orientation))
        self.setMouseTracking(True)

    def place(self, position: float, length: int) -> None:
        """Puts the handle centered on `position` (parent coordinates, along its axis), as long as the parent."""
        start = round(position - HANDLE_THICKNESS / 2)
        if self.orientation == Qt.Orientation.Vertical:
            self.setGeometry(0, start, length, HANDLE_THICKNESS)
        else:
            self.setGeometry(start, 0, HANDLE_THICKNESS, length)
        self.raise_()
        self.show()

    def position(self) -> float:
        """The center of the handle in its parent's coordinates, along its axis."""
        center = QPointF(self.geometry().center())
        return center.y() if self.orientation == Qt.Orientation.Vertical else center.x()

    def _along(self, event: QMouseEvent) -> float:
        parent_point = self.mapToParent(event.position().toPoint())
        return parent_point.y() if self.orientation == Qt.Orientation.Vertical else parent_point.x()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        paint_grip(painter, QRectF(self.rect()), self.orientation, self.is_hovered or self.is_dragged)

    def enterEvent(self, event: QEnterEvent) -> None:
        self.is_hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.is_hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.is_dragged = True
            self._press_offset = self._along(event) - self.position()
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.is_dragged:
            self.position_requested.emit(self._along(event) - self._press_offset)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.is_dragged:
            self.is_dragged = False
            self.update()
            self.released.emit()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_requested.emit()
