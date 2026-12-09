"""Los controles de los acordes en la barra de la vista Notes: de dónde salen (audio o notas), cómo se escriben
(nombres, grados o ambos) y si se simplifican a la tríada. Cada uno vuelve a su valor con el clic derecho."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QPushButton, QWidget

from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.live_text import bind_text, bind_tooltip, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.work.view_state import DEFAULT_CHORD_SOURCE, DEFAULT_CHORD_STYLE

CONTROLS_SPACING = 8


class ChordControls(QWidget):
    """Emite `changed(source, style, is_simplified)` cuando la persona toca cualquiera de los 3."""

    changed = Signal(str, str, bool)
    analyze_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.source_control = SegmentedControl()
        self.source_control.setObjectName("ChordSource")
        self.source_control.add_option("audio", lambda: translate("ChordControls", "Audio"),
                                       lambda: translate("ChordControls", "Chords read from the audio"))
        self.source_control.add_option("notes", lambda: translate("ChordControls", "Notes"),
                                       lambda: translate("ChordControls", "Chords read from the transcribed notes"))
        self.style_control = SegmentedControl()
        self.style_control.setObjectName("ChordStyle")
        self.style_control.add_option("names", lambda: translate("ChordControls", "Names"),
                                      lambda: translate("ChordControls", "Chord names (Am)"))
        self.style_control.add_option("degrees", lambda: translate("ChordControls", "Degrees"),
                                      lambda: translate("ChordControls", "Roman numerals in the key (vi)"))
        self.style_control.add_option("both", lambda: translate("ChordControls", "Both"),
                                      lambda: translate("ChordControls", "Name and degree (Am · vi)"))
        self.simplified_check = QCheckBox()
        self.simplified_check.setObjectName("ChordSimplified")
        self.simplified_check.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bind_text(self.simplified_check, lambda: translate("ChordControls", "Simple"))
        bind_tooltip(self.simplified_check, lambda: translate("ChordControls", "Reduce each chord to its triad"))
        self.analyze_button = QPushButton()
        self.analyze_button.setObjectName("AnalyzeChords")
        self.analyze_button.setProperty("variant", "ghost")
        self.analyze_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.analyze_button.setCursor(Qt.CursorShape.PointingHandCursor)
        bind_text(self.analyze_button, lambda: translate("ChordControls", "Read chords from audio"))
        bind_tooltip(self.analyze_button, lambda: translate(
            "ChordControls", "Find the chords in the recording (runs in the background, takes about a second a minute)"))
        self.analyze_button.clicked.connect(self.analyze_requested)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(CONTROLS_SPACING)
        for widget in (self.analyze_button, self.source_control, self.style_control, self.simplified_check):
            layout.addWidget(widget)
        self.source_control.selected.connect(self._emit_changed)
        self.style_control.selected.connect(self._emit_changed)
        self.simplified_check.clicked.connect(self._emit_changed)
        enable_reset_on_right_click(self.source_control, lambda: self.reset_option("source"),
                                    lambda: translate("ChordControls", "Audio"))
        enable_reset_on_right_click(self.style_control, lambda: self.reset_option("style"),
                                    lambda: translate("ChordControls", "Names"))
        enable_reset_on_right_click(self.simplified_check, lambda: self.reset_option("simplified"),
                                    lambda: translate("ChordControls", "off"))

    def set_has_chords(self, has_chords: bool) -> None:
        """Sin acordes del audio se ofrece leerlos; con ellos, elegir de dónde salen."""
        self.analyze_button.setVisible(not has_chords)
        self.source_control.setVisible(has_chords)

    def options(self) -> tuple[str, str, bool]:
        return self.source_control.current(), self.style_control.current(), self.simplified_check.isChecked()

    def show_options(self, source: str, style: str, is_simplified: bool) -> None:
        """Marca los valores guardados sin avisar."""
        self.source_control.set_current(source)
        self.style_control.set_current(style)
        self.simplified_check.setChecked(is_simplified)

    def choose_source(self, source: str) -> None:
        self.source_control.set_current(source)
        self._emit_changed()

    def choose_style(self, style: str) -> None:
        self.style_control.set_current(style)
        self._emit_changed()

    def toggle_simplified(self) -> None:
        self.simplified_check.setChecked(not self.simplified_check.isChecked())
        self._emit_changed()

    def reset_option(self, name: str) -> None:
        if name == "source":
            self.source_control.set_current(DEFAULT_CHORD_SOURCE)
        elif name == "style":
            self.style_control.set_current(DEFAULT_CHORD_STYLE)
        else:
            self.simplified_check.setChecked(False)
        self._emit_changed()

    def _emit_changed(self, *_ignored) -> None:
        self.changed.emit(*self.options())
