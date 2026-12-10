"""Selección de notas en los rollos de piano (piano roll y cascada): qué nota hay bajo el puntero, cuáles toca el
rectángulo, cómo se resaltan las elegidas y cómo se separa un clic de un arrastre."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt

DRAG_DISTANCE = 4.0
HALO_ALPHA = 0.92
HALO_MARGIN = 2.0
LIGHTEN_AMOUNT = 0.45
BAND_FILL_ALPHA = 0.16
BAND_BORDER_ALPHA = 0.85


def rect_at_point(rects: np.ndarray, x: float, y: float, slack: float = 1.0) -> int | None:
    """Índice del último rectángulo (el que se pinta encima) que contiene el punto, con `slack` px de margen."""
    if not len(rects):
        return None
    inside = ((rects[:, 0] - slack <= x) & (x <= rects[:, 0] + rects[:, 2] + slack)
              & (rects[:, 1] - slack <= y) & (y <= rects[:, 1] + rects[:, 3] + slack))
    found = np.flatnonzero(inside)
    return int(found[-1]) if len(found) else None


def rects_in_box(rects: np.ndarray, box: QRectF) -> np.ndarray:
    """Índices de los rectángulos que tocan la caja."""
    if not len(rects):
        return np.zeros(0, dtype=np.int64)
    touching = ((rects[:, 0] <= box.right()) & (rects[:, 0] + rects[:, 2] >= box.left())
                & (rects[:, 1] <= box.bottom()) & (rects[:, 1] + rects[:, 3] >= box.top()))
    return np.flatnonzero(touching)


def lighten(colors: np.ndarray) -> np.ndarray:
    """Acerca colores premultiplicados al blanco (con su misma opacidad) para resaltar las notas elegidas."""
    colors = np.asarray(colors, dtype=np.float32)
    white = np.repeat(colors[:, 3:4], 4, axis=1)
    return colors * (1.0 - LIGHTEN_AMOUNT) + white * LIGHTEN_AMOUNT


def halo_rects(rects: np.ndarray) -> np.ndarray:
    return rects + np.array([-HALO_MARGIN, -HALO_MARGIN, 2 * HALO_MARGIN, 2 * HALO_MARGIN])


class PointerGesture:
    """Separa un clic de un arrastre y recuerda qué se apretó: una nota, una tecla modificadora, el punto."""

    def __init__(self) -> None:
        self.origin = QPointF()
        self.modifiers = Qt.KeyboardModifier.NoModifier
        self.hit: int | None = None
        self.kind = "idle"  # idle, click (todavía puede ser un clic), box (rectángulo) o scrub (mover el tiempo)

    def begin(self, position: QPointF, modifiers: Qt.KeyboardModifier, hit: int | None) -> None:
        self.origin = QPointF(position)
        self.modifiers = modifiers
        self.hit = hit
        self.kind = "click"

    def has_modifier(self) -> bool:
        return bool(self.modifiers & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier))

    def move(self, position: QPointF) -> str:
        """Con Mayús o Ctrl el arrastre dibuja un rectángulo; sin ellas mueve el tiempo, como siempre."""
        if self.kind == "click":
            delta = position - self.origin
            if abs(delta.x()) >= DRAG_DISTANCE or abs(delta.y()) >= DRAG_DISTANCE:
                self.kind = "box" if self.has_modifier() else "scrub"
        return self.kind

    def box(self, position: QPointF) -> QRectF:
        return QRectF(self.origin, position).normalized()

    def selection_mode(self) -> str:
        """Mayús suma en el rectángulo; Ctrl lo reemplaza. En un clic, Mayús o Ctrl alternan la nota."""
        if self.kind == "box":
            return "add" if self.modifiers & Qt.KeyboardModifier.ShiftModifier else "replace"
        return "toggle" if self.has_modifier() else "replace"

    def reset(self) -> None:
        self.hit = None
        self.kind = "idle"
