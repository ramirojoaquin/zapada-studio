"""Layout direction of the interface. Right-to-left languages mirror the whole interface, but time and pitch run left
to right on every musical canvas whatever the language, so this module is the only place that decides it."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

RIGHT_TO_LEFT_LANGUAGES = frozenset({"ar", "he", "fa", "ur"})


def is_right_to_left(language: str) -> bool:
    """Whether a language code such as "ar" or "ar_EG" is written from right to left."""
    return language.replace("-", "_").split("_")[0] in RIGHT_TO_LEFT_LANGUAGES


def apply_layout_direction(language: str) -> None:
    """Mirrors every window for a right-to-left language; widgets fixed by `keep_left_to_right` stay as they are."""
    QGuiApplication.setLayoutDirection(
        Qt.LayoutDirection.RightToLeft if is_right_to_left(language) else Qt.LayoutDirection.LeftToRight)


def keep_left_to_right(widget: QWidget) -> None:
    """Pins a musical canvas (roll, staff, strings, winds, drums, keyboard, spectrogram, timeline) to left to right."""
    widget.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
