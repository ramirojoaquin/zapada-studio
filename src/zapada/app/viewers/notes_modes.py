"""Cómo muestra las notas cada visor con alturas: su representación (tablatura, fichas, barras...) o el pianoroll en
Scroll o Falling (VIS-28). Un control en la barra de cada visor (`NotesModeOptions`) y quien guarda la elección por obra
(`NotesModes`, en view.json `stage.viewer_options.<visor>.notes`) y se la da a su lienzo."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QT_TRANSLATE_NOOP, QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.live_text import translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.roll_lane import FALLING, SCROLL
from zapada.app.work.view_state import NOTES_MODES, NOTES_OPTION, NOTES_OWN, NOTES_VIEWERS, ViewerOptions

# Cómo se llama la representación propia de cada visor en su control.
OWN_LABELS = {
    "roll": QT_TRANSLATE_NOOP("NotesModeOptions", "Roll"), "tablature": QT_TRANSLATE_NOOP("NotesModeOptions", "Tab"),
    "guitar": QT_TRANSLATE_NOOP("NotesModeOptions", "Tab"), "bass-4-string": QT_TRANSLATE_NOOP("NotesModeOptions", "Tab"),
    "ukulele": QT_TRANSLATE_NOOP("NotesModeOptions", "Strum"), "violin": QT_TRANSLATE_NOOP("NotesModeOptions", "Notes"),
    "woodwind": QT_TRANSLATE_NOOP("NotesModeOptions", "Chips"), "valves": QT_TRANSLATE_NOOP("NotesModeOptions", "Chips"),
    "slide": QT_TRANSLATE_NOOP("NotesModeOptions", "Chips"), "harmonica": QT_TRANSLATE_NOOP("NotesModeOptions", "Holes"),
    "bandoneon": QT_TRANSLATE_NOOP("NotesModeOptions", "Buttons"),
    "button-accordion": QT_TRANSLATE_NOOP("NotesModeOptions", "Buttons"),
    "drum-kit": QT_TRANSLATE_NOOP("NotesModeOptions", "Lanes"), "voice": QT_TRANSLATE_NOOP("NotesModeOptions", "Bars"),
}


class NotesModeOptions(QWidget):
    """El control Notas: de la barra de un visor (su representación, Scroll o Falling). Emite `mode_chosen`."""

    mode_chosen = Signal(str)

    def __init__(self, viewer: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self.control = SegmentedControl()
        tip = lambda: translate("NotesModeOptions", "How the notes are drawn: the viewer's own, or the piano roll")
        self.control.add_option(NOTES_OWN, lambda: translate("NotesModeOptions", OWN_LABELS[viewer]), tip)
        self.control.add_option(SCROLL, lambda: translate("NotesModeOptions", "Scroll"),
                                lambda: translate("NotesModeOptions", "Piano roll scrolling sideways"), "painted.roll")
        self.control.add_option(FALLING, lambda: translate("NotesModeOptions", "Falling"),
                                lambda: translate("NotesModeOptions", "Piano roll falling toward the instrument"),
                                "painted.falling")
        self.control.selected.connect(self.mode_chosen)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.control)
        enable_reset_on_right_click(self.control, lambda: self.mode_chosen.emit(NOTES_OWN),
                                    lambda: translate("NotesModeOptions", OWN_LABELS[viewer]))

    def show_mode(self, mode: str) -> None:
        self.control.set_current(mode)


class NotesModes(QObject):
    """La elección de cada visor y su aplicación al lienzo. `options_changed` avisa que cambió: la vista de obra guarda."""

    options_changed = Signal()
    mode_applied = Signal(str, str)

    def __init__(self, widgets: dict[str, NotesModeOptions], canvases: dict[str, QWidget],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.widgets = widgets
        self.canvases = canvases
        self._modes: dict[str, str] = {}
        for viewer, widget in widgets.items():
            widget.mode_chosen.connect(lambda mode, name=viewer: self.choose(name, mode))
            canvases[viewer].setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    def mode(self, viewer: str) -> str:
        return self._modes.get(viewer, NOTES_OWN)

    def options(self) -> ViewerOptions:
        """Las elecciones (sin la representación propia) para view.json `stage.viewer_options`."""
        return {viewer: {NOTES_OPTION: mode} for viewer, mode in self._modes.items()}

    def set_options(self, options: ViewerOptions) -> None:
        """Las elecciones guardadas de la obra, sin avisar."""
        self._modes = {viewer: values[NOTES_OPTION] for viewer, values in options.items()
                       if viewer in NOTES_VIEWERS and values.get(NOTES_OPTION) in NOTES_MODES}
        for viewer in self.widgets:
            self._apply(viewer)

    def choose(self, viewer: str, mode: str) -> None:
        if mode == self.mode(viewer):
            self.widgets[viewer].show_mode(mode)
            return
        if mode:
            self._modes[viewer] = mode
        else:
            self._modes.pop(viewer, None)
        self._apply(viewer)
        self.options_changed.emit()

    def cycle(self, viewer: str) -> None:
        """Pasa a la siguiente: su representación, Scroll, Falling y otra vez su representación."""
        order = (NOTES_OWN, *NOTES_MODES)
        self.choose(viewer, order[(order.index(self.mode(viewer)) + 1) % len(order)])

    def _apply(self, viewer: str) -> None:
        mode = self.mode(viewer)
        self.widgets[viewer].show_mode(mode)
        self.canvases[viewer].set_notes_mode(mode)
        self.mode_applied.emit(viewer, mode)

    def viewer_of(self, widget: QWidget | None, is_shown: Callable[[str], bool]) -> str:
        """El visor al que pertenece un widget (el que tiene el foco o está bajo el cursor), o "" si ninguno."""
        while widget is not None:
            for viewer, canvas in self.canvases.items():
                if widget is canvas and is_shown(viewer):
                    return viewer
            widget = widget.parentWidget()
        return ""
