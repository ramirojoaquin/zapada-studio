"""Dígitos de la digitación sugerida (COMP-10) sobre las notas y las teclas: el dedo de cada nota, de 1 (pulgar) a 5."""
from __future__ import annotations

import numpy as np
from PySide6.QtGui import QColor, QFont

FINGER_FONT_PIXELS = 11
FINGER_COLOR = QColor(255, 255, 255, 240)
FINGER_KEY_COLOR = QColor(20, 20, 24, 235)
DIGIT_WIDTH = 6.0  # ancho lógico aproximado de un dígito, para centrarlo
MIN_LABELED_NOTE_WIDTH = 9.0
MIN_LABELED_NOTE_HEIGHT = 12.0
MIN_KEY_WIDTH = 8.0


def finger_font() -> QFont:
    font = QFont()
    font.setPixelSize(FINGER_FONT_PIXELS)
    font.setBold(True)
    return font


def fingers_at(index, positions: np.ndarray) -> np.ndarray | None:
    """Dedos de las notas en esas posiciones del índice; None si el índice no sabe digitar (sin manos)."""
    fingers = getattr(index, "fingers", None)
    return None if fingers is None else fingers()[positions]
