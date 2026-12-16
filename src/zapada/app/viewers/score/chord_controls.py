"""The chord controls in the bar of the Notes view: where they come from (audio or notes), how they are written
(names, degrees or both), whether they are simplified to the triad and whether the chords read from the audio show
their expanded level (extensions and passing chords as they sound) instead of the general one. Each one goes back to
its value with a right click."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from zapada.app.ui.controls import ChipButton, SegmentedControl
from zapada.app.ui.live_text import bind_text, bind_tooltip, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.works.view_state import DEFAULT_CHORD_SOURCE, DEFAULT_CHORD_STYLE

CONTROLS_SPACING = 8


class ChordControls(QWidget):
    """Emits `changed(source, style, is_simplified)` when the person touches any of the first 3 and
    `level_changed(is_expanded)` when they switch between the general and the expanded chords."""

    changed = Signal(str, str, bool)
    level_changed = Signal(bool)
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
        self.simplified_check = ChipButton(lambda: translate("ChordControls", "Simplify"), "",
                                           lambda: translate("ChordControls", "Reduce each chord to its triad"),
                                           is_checkable=True)
        self.simplified_check.setObjectName("ChordSimplified")
        self.expanded_check = ChipButton(lambda: translate("ChordControls", "Expanded"), "",
                                         lambda: translate(
                                             "ChordControls",
                                             "Show the extensions, alterations and passing chords as they sound"),
                                         is_checkable=True)
        self.expanded_check.setObjectName("ChordExpanded")
        self.analyze_button = QPushButton()
        self.analyze_button.setObjectName("AnalyzeChords")
        self.analyze_button.setProperty("variant", "ghost")
        self.analyze_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.analyze_button.setCursor(Qt.CursorShape.PointingHandCursor)
        bind_text(self.analyze_button, lambda: translate("ChordControls", "Read chords from audio"))
        bind_tooltip(self.analyze_button, lambda: translate(
            "ChordControls",
            "Find the chords in the recording (runs in the background, takes about a second a minute)"))
        self.analyze_button.clicked.connect(self.analyze_requested)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(CONTROLS_SPACING)
        for widget in (self.analyze_button, self.source_control, self.style_control, self.simplified_check,
                       self.expanded_check):
            layout.addWidget(widget)
        self.source_control.selected.connect(self._emit_changed)
        self.style_control.selected.connect(self._emit_changed)
        self.simplified_check.clicked.connect(self._emit_changed)
        self.expanded_check.clicked.connect(lambda: self.level_changed.emit(self.expanded_check.isChecked()))
        enable_reset_on_right_click(self.source_control, lambda: self.reset_option("source"),
                                    lambda: translate("ChordControls", "Audio"))
        enable_reset_on_right_click(self.style_control, lambda: self.reset_option("style"),
                                    lambda: translate("ChordControls", "Names"))
        enable_reset_on_right_click(self.simplified_check, lambda: self.reset_option("simplified"),
                                    lambda: translate("ChordControls", "off"))
        enable_reset_on_right_click(self.expanded_check, lambda: self.choose_expanded(False),
                                    lambda: translate("ChordControls", "off"))

    def set_has_chords(self, has_chords: bool) -> None:
        """Without chords from the audio it offers to read them; with them, to choose where they come from."""
        self.analyze_button.setVisible(not has_chords)
        self.source_control.setVisible(has_chords)
        self.expanded_check.setVisible(has_chords)

    def options(self) -> tuple[str, str, bool]:
        return self.source_control.current(), self.style_control.current(), self.simplified_check.isChecked()

    def show_options(self, source: str, style: str, is_simplified: bool) -> None:
        """Marks the saved values without notifying."""
        self.source_control.set_current(source)
        self.style_control.set_current(style)
        self.simplified_check.setChecked(is_simplified)

    def show_level(self, is_expanded: bool) -> None:
        """Marks the saved level without notifying."""
        self.expanded_check.setChecked(is_expanded)

    def choose_expanded(self, is_expanded: bool) -> None:
        self.expanded_check.setChecked(is_expanded)
        self.level_changed.emit(is_expanded)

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
