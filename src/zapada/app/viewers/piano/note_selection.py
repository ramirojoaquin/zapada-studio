"""Note selection in the piano rolls (piano roll and falling roll): which note is under the pointer, which ones the
box touches, how the chosen ones are highlighted and how a click is told from a drag."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt

DRAG_DISTANCE = 4.0
HALO_ALPHA = 0.92
HALO_MARGIN = 2.0
LIGHTEN_AMOUNT = 0.45
BAND_FILL_ALPHA = 0.16
BAND_BORDER_ALPHA = 0.85

# What a pointer gesture turned out to be: nothing yet, a click (it can still become a drag), a selection box or a
# scrub of the time.
GESTURE_IDLE, GESTURE_CLICK, GESTURE_BOX, GESTURE_SCRUB = "idle", "click", "box", "scrub"
# How a selection combines with the current one: only these notes, these added, or each one flipped.
SELECT_REPLACE, SELECT_ADD, SELECT_TOGGLE = "replace", "add", "toggle"


def rect_at_point(rects: np.ndarray, x: float, y: float, slack: float = 1.0) -> int | None:
    """Index of the last rectangle (the one painted on top) that holds the point, with `slack` px of margin."""
    if not len(rects):
        return None
    inside = ((rects[:, 0] - slack <= x) & (x <= rects[:, 0] + rects[:, 2] + slack)
              & (rects[:, 1] - slack <= y) & (y <= rects[:, 1] + rects[:, 3] + slack))
    found = np.flatnonzero(inside)
    return int(found[-1]) if len(found) else None


def rects_in_box(rects: np.ndarray, box: QRectF) -> np.ndarray:
    """Indexes of the rectangles that touch the box."""
    if not len(rects):
        return np.zeros(0, dtype=np.int64)
    touching = ((rects[:, 0] <= box.right()) & (rects[:, 0] + rects[:, 2] >= box.left())
                & (rects[:, 1] <= box.bottom()) & (rects[:, 1] + rects[:, 3] >= box.top()))
    return np.flatnonzero(touching)


def lighten(colors: np.ndarray) -> np.ndarray:
    """Brings premultiplied colors closer to white (with the same opacity) to highlight the chosen notes."""
    colors = np.asarray(colors, dtype=np.float32)
    white = np.repeat(colors[:, 3:4], 4, axis=1)
    return colors * (1.0 - LIGHTEN_AMOUNT) + white * LIGHTEN_AMOUNT


def halo_rects(rects: np.ndarray) -> np.ndarray:
    return rects + np.array([-HALO_MARGIN, -HALO_MARGIN, 2 * HALO_MARGIN, 2 * HALO_MARGIN])


class PointerGesture:
    """Tells a click from a drag and remembers what was pressed: a note, a modifier key, the point."""

    def __init__(self) -> None:
        self.origin = QPointF()
        self.modifiers = Qt.KeyboardModifier.NoModifier
        self.hit: int | None = None
        self.kind = GESTURE_IDLE

    def begin(self, position: QPointF, modifiers: Qt.KeyboardModifier, hit: int | None) -> None:
        self.origin = QPointF(position)
        self.modifiers = modifiers
        self.hit = hit
        self.kind = GESTURE_CLICK

    def has_modifier(self) -> bool:
        return bool(self.modifiers & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier))

    def move(self, position: QPointF) -> str:
        """With Shift or Ctrl a drag draws a box; without them it moves the time."""
        if self.kind == GESTURE_CLICK:
            delta = position - self.origin
            if abs(delta.x()) >= DRAG_DISTANCE or abs(delta.y()) >= DRAG_DISTANCE:
                self.kind = GESTURE_BOX if self.has_modifier() else GESTURE_SCRUB
        return self.kind

    def box(self, position: QPointF) -> QRectF:
        return QRectF(self.origin, position).normalized()

    def selection_mode(self) -> str:
        """Shift adds the box to the selection; Ctrl replaces it. In a click, Shift or Ctrl flip the note."""
        if self.kind == GESTURE_BOX:
            return SELECT_ADD if self.modifiers & Qt.KeyboardModifier.ShiftModifier else SELECT_REPLACE
        return SELECT_TOGGLE if self.has_modifier() else SELECT_REPLACE

    def reset(self) -> None:
        self.hit = None
        self.kind = GESTURE_IDLE
