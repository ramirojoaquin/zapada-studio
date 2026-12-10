"""Digits of the suggested fingering (COMP-10) over the notes and the keys: the finger of each note, from 1 (thumb)
to 5."""
from __future__ import annotations

import numpy as np
from PySide6.QtGui import QColor, QFont

FINGER_FONT_PIXELS = 11
FINGER_COLOR = QColor(255, 255, 255, 240)
FINGER_KEY_COLOR = QColor(20, 16, 13, 235)
DIGIT_WIDTH = 6.0  # approximate logical width of a digit, to center it
MIN_LABELED_NOTE_WIDTH = 9.0
MIN_LABELED_NOTE_HEIGHT = 12.0
MIN_KEY_WIDTH = 8.0


def finger_font() -> QFont:
    font = QFont()
    font.setPixelSize(FINGER_FONT_PIXELS)
    font.setBold(True)
    return font


def fingers_at(index, positions: np.ndarray) -> np.ndarray | None:
    """Fingers of the notes at those index positions; None if the index cannot finger (no hands)."""
    fingers = getattr(index, "fingers", None)
    return None if fingers is None else fingers()[positions]
