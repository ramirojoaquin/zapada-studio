"""Where the main window goes on its screen: restored sizes are clamped to the available area and a window that leaves
maximized mode is centered, so no part of it is left under a panel or off the screen. Pure geometry, no widgets."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize

DEFAULT_WINDOW_SIZE = QSize(1500, 900)


def fit_size(size: QSize, available: QRect, minimum: QSize | None = None) -> QSize:
    """`size` reduced, if needed, to the available area, but never below `minimum` (the smallest the window can be)."""
    fitted = QSize(min(size.width(), available.width()), min(size.height(), available.height()))
    return fitted.expandedTo(minimum) if minimum is not None else fitted


def centered_in(size: QSize, available: QRect, minimum: QSize | None = None) -> QRect:
    """A rectangle of `size` (reduced to fit) centered in the available area; one larger than the area (the minimum
    size does not fit) starts at its top left corner."""
    fitted = fit_size(size, available, minimum)
    top_left = QPoint(available.x() + max((available.width() - fitted.width()) // 2, 0),
                      available.y() + max((available.height() - fitted.height()) // 2, 0))
    return QRect(top_left, fitted)


def clamp_to_screen(geometry: QRect, available: QRect, minimum: QSize | None = None) -> QRect:
    """`geometry` with its size reduced to the available area (never below `minimum`) and moved the least needed to lie
    inside it; a window larger than the area keeps its top left corner on it."""
    size = fit_size(geometry.size(), available, minimum)
    left = max(min(geometry.x(), available.right() + 1 - size.width()), available.left())
    top = max(min(geometry.y(), available.bottom() + 1 - size.height()), available.top())
    return QRect(QPoint(left, top), size)
