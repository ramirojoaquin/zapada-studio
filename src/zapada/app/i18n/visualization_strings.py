"""Textos de keyboard.py y falling_roll.py (contexto "Visualization"), que usan su propia función tr() y
pyside6-lupdate no reconoce; este archivo solo existe para que zapada-studio update-translations los extraiga.
Mantener sincronizado con esos dos módulos."""
from PySide6.QtCore import QT_TRANSLATE_NOOP

VISUALIZATION_STRINGS = (
    QT_TRANSLATE_NOOP("Visualization", "Drag the handles to align the keyboard with the video. "
                                       "Double click a handle to reset."),
    QT_TRANSLATE_NOOP("Visualization",
                      "Wheel: seek. Ctrl+wheel: change how much of the future is visible. Drag: scrub. "
                                       "Click: select a note. Shift+click: add or remove. Ctrl+drag: select a box. "
                                       "Right click: change hand."),
)
