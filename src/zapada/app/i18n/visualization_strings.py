"""Texts of keyboard.py and falling_roll.py (context "Visualization"), which use their own tr() that pyside6-lupdate
does not recognize; this file only exists so zapada-studio update-translations extracts them. Keep it in sync with those
two modules."""
from PySide6.QtCore import QT_TRANSLATE_NOOP

VISUALIZATION_STRINGS = (
    QT_TRANSLATE_NOOP("Visualization", "Drag the handles to align the keyboard with the video. "
                                       "Double click a handle to reset."),
    QT_TRANSLATE_NOOP("Visualization",
                      "Wheel: seek. Ctrl+wheel: change how much of the future is visible. Drag: scrub. "
                                       "Click: select a note. Shift+click: add or remove. Ctrl+drag: select a box. "
                                       "Right click: change hand."),
)
