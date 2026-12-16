"""How each viewer with pitches shows the notes: its own representation (tablature, compact chips, bars...) or the
piano roll in Scroll or Falling. The viewers with a lane start in Scroll (`view_state.default_notes_mode`). A control in
the bar of each viewer (`NotesModeOptions`) and the keeper of the choice per work (`NotesModes`, in view.json
`stage.viewer_options.<viewer>.notes`), which hands it to its canvas."""
from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from PySide6.QtCore import QT_TRANSLATE_NOOP, QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from zapada.app.ui.bar_help import explain
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.live_text import translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.roll_lane import FALLING, SCROLL
from zapada.works.view_state import (
    NOTES_MODES,
    NOTES_OPTION,
    NOTES_OWN,
    NOTES_VIEWERS,
    ViewerOptions,
    default_notes_mode,
)

# What the own representation of each viewer is called in its control: "Fingering" in the fingering viewers, whose own
# lane only writes the fingering of each note, without its pitch; "Lane" in the Roll viewer, whose piano roll is the
# Roll option.
OWN_LABELS = {
    "roll": QT_TRANSLATE_NOOP("NotesModeOptions", "Lane"), "tablature": QT_TRANSLATE_NOOP("NotesModeOptions", "Tab"),
    "guitar": QT_TRANSLATE_NOOP("NotesModeOptions", "Tab"),
    "bass-4-string": QT_TRANSLATE_NOOP("NotesModeOptions", "Tab"),
    "ukulele": QT_TRANSLATE_NOOP("NotesModeOptions", "Strum"), "violin": QT_TRANSLATE_NOOP("NotesModeOptions", "Notes"),
    "woodwind": QT_TRANSLATE_NOOP("NotesModeOptions", "Fingering"),
    "valves": QT_TRANSLATE_NOOP("NotesModeOptions", "Fingering"),
    "slide": QT_TRANSLATE_NOOP("NotesModeOptions", "Fingering"),
    "harmonica": QT_TRANSLATE_NOOP("NotesModeOptions", "Fingering"),
    "bandoneon": QT_TRANSLATE_NOOP("NotesModeOptions", "Fingering"),
    "button-accordion": QT_TRANSLATE_NOOP("NotesModeOptions", "Fingering"),
    "piano-accordion": QT_TRANSLATE_NOOP("NotesModeOptions", "Fingering"),
    "drum-kit": QT_TRANSLATE_NOOP("NotesModeOptions", "Lanes"), "voice": QT_TRANSLATE_NOOP("NotesModeOptions", "Bars"),
    "percussion": QT_TRANSLATE_NOOP("NotesModeOptions", "Lanes"),
}


# The viewers whose own representation comes in more than one drawing: each is one more option of the same control,
# before Roll and Falling (key, label, tooltip, icon). The first one is the viewer's own label above; the choice is kept
# by the viewer's own settings (the drums' layout, the ukulele's lane), which `variant_chosen` hands over.
OWN_VARIANTS: dict[str, tuple[tuple[str, str, str, str], ...]] = {
    "drum-kit": (
        ("lanes", QT_TRANSLATE_NOOP("NotesModeOptions", "Lanes"),
         QT_TRANSLATE_NOOP("NotesModeOptions", "One lane per piece of the kit"), "ph.rows"),
        ("staff", QT_TRANSLATE_NOOP("NotesModeOptions", "Staff"),
         QT_TRANSLATE_NOOP("NotesModeOptions", "The hits on a drum staff"), "ph.music-notes"),
        ("score", QT_TRANSLATE_NOOP("NotesModeOptions", "Score"),
         QT_TRANSLATE_NOOP("NotesModeOptions", "The hits written as a score, with note values, rests and bars from "
                                               "the beats of the work"), "ph.music-note-simple"),
    ),
    "percussion": (
        ("lanes", QT_TRANSLATE_NOOP("NotesModeOptions", "Lanes"),
         QT_TRANSLATE_NOOP("NotesModeOptions", "One lane per instrument"), "ph.rows"),
        ("score", QT_TRANSLATE_NOOP("NotesModeOptions", "Score"),
         QT_TRANSLATE_NOOP("NotesModeOptions", "The hits written as a score, with note values, rests and bars from "
                                               "the beats of the work"), "ph.music-note-simple"),
    ),
    "ukulele": (
        ("strum", QT_TRANSLATE_NOOP("NotesModeOptions", "Strum"),
         QT_TRANSLATE_NOOP("NotesModeOptions", "Shows the suggested strumming under the neck"), ""),
        ("tablature", QT_TRANSLATE_NOOP("NotesModeOptions", "Tab"),
         QT_TRANSLATE_NOOP("NotesModeOptions", "Shows the tablature under the neck"), ""),
    ),
}
OWN_PREFIX = "own:"
# Viewers whose notes have no pitch to draw in a piano roll: their control offers only their own drawings.
OWN_ONLY_VIEWERS = frozenset({"percussion"})


class NotesModeCanvas(Protocol):
    """The canvas of a viewer that shows its notes in its own representation or in the roll."""

    def set_notes_mode(self, mode: str) -> None: ...


class NotesModeOptions(QWidget):
    """The Notes control of a viewer bar (its own representation, Roll or Falling). Emits `mode_chosen`; in a viewer
    with several own drawings (`OWN_VARIANTS`), choosing one of them also emits `variant_chosen`."""

    mode_chosen = Signal(str)
    variant_chosen = Signal(str)

    def __init__(self, viewer: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self.control = SegmentedControl()
        default = default_notes_mode(viewer)
        self.variants = OWN_VARIANTS.get(viewer, ())
        self.variant = self.variants[0][0] if self.variants else ""
        if self.variants:
            for key, label, tooltip, icon_name in self.variants:
                self.control.add_option(OWN_PREFIX + key, lambda label=label: translate("NotesModeOptions", label),
                                        lambda tooltip=tooltip: translate("NotesModeOptions", tooltip), icon_name)
        else:
            tip = lambda: translate("NotesModeOptions", "The notes drawn the way this viewer does it")
            self.control.add_option(NOTES_OWN, lambda: translate("NotesModeOptions", OWN_LABELS[viewer]), tip)
        if viewer not in OWN_ONLY_VIEWERS:
            roll_tip = lambda: translate("NotesModeOptions",
                                         "The notes as a piano roll that moves sideways: each note is a block at its "
                                         "pitch")
            self.control.add_option(SCROLL, lambda: translate("NotesModeOptions", "Roll"), roll_tip, "painted.roll")
            self.control.add_option(FALLING, lambda: translate("NotesModeOptions", "Falling"),
                                    lambda: translate("NotesModeOptions",
                                                      "The notes as a piano roll that falls toward the instrument"),
                                    "painted.falling")
        self.control.selected.connect(self._on_selected)
        if viewer in OWN_ONLY_VIEWERS:
            help_text = lambda: translate("NotesModeOptions",
                                          "Lanes draws one lane per instrument with its hits coming; Score writes "
                                          "them as notation, with the cursor in time.")
        elif default == NOTES_OWN:
            help_text = lambda: translate("NotesModeOptions",
                                          "Choose the drawing of this viewer, or the piano roll in Roll (moves "
                                          "sideways) or Falling (drops toward the instrument). Use the roll if you "
                                          "read notes better there.")
        else:
            help_text = lambda: translate(
                "NotesModeOptions",
                "Roll is a piano roll that moves sideways: each note is a block at its pitch, as long as it lasts, "
                "with its fingering inside and its name beside it. Falling drops the same roll toward the instrument. "
                "{own} is the short version: only the fingering of each note, without its pitch.").format(
                own=translate("NotesModeOptions", OWN_LABELS[viewer]))
        explain(self.control, lambda: translate("NotesModeOptions", "How the notes are drawn"), help_text)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.control)
        default_label = OWN_LABELS[viewer] if default == NOTES_OWN else "Roll"
        enable_reset_on_right_click(self.control, self._reset, lambda: translate("NotesModeOptions", default_label))

    def _on_selected(self, key: str) -> None:
        if key.startswith(OWN_PREFIX):
            self.variant = key.removeprefix(OWN_PREFIX)
            self.variant_chosen.emit(self.variant)
            key = NOTES_OWN
        self.mode_chosen.emit(key)

    def _reset(self) -> None:
        default = default_notes_mode(self.viewer)
        if self.variants and default == NOTES_OWN:
            self.variant = self.variants[0][0]
            self.variant_chosen.emit(self.variant)
        self.mode_chosen.emit(default)

    def mode_button(self, mode: str):
        """The button of a mode: for the own representation, that of the own drawing kept."""
        return self.control.button(OWN_PREFIX + self.variant if mode == NOTES_OWN and self.variants else mode)

    def current_mode(self) -> str:
        """The mode marked: `NOTES_OWN` for any own drawing."""
        current = self.control.current()
        return NOTES_OWN if current.startswith(OWN_PREFIX) else current

    def show_mode(self, mode: str) -> None:
        self.control.set_current(OWN_PREFIX + self.variant if mode == NOTES_OWN and self.variants else mode)

    def show_variant(self, variant: str) -> None:
        """The own drawing the viewer keeps (without notifying); it is marked while the own representation shows."""
        if variant not in (key for key, *_rest in self.variants):
            return
        self.variant = variant
        if self.control.current() in (NOTES_OWN, *(OWN_PREFIX + key for key, *_rest in self.variants)):
            self.control.set_current(OWN_PREFIX + variant)


class NotesModes(QObject):
    """The choice of each viewer and its application to the canvas. `options_changed` says it changed: the work view
    saves."""

    options_changed = Signal()
    mode_applied = Signal(str, str)

    def __init__(self, widgets: dict[str, NotesModeOptions], canvases: dict[str, NotesModeCanvas],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.widgets = widgets
        self.canvases = canvases
        self._modes: dict[str, str] = {}
        for viewer, widget in widgets.items():
            widget.mode_chosen.connect(lambda mode, name=viewer: self.choose(name, mode))
            canvases[viewer].setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            self._apply(viewer)

    def mode(self, viewer: str) -> str:
        return self._modes.get(viewer, default_notes_mode(viewer))

    def options(self) -> ViewerOptions:
        """The choices (only those that differ from the viewer's default) for view.json `stage.viewer_options`."""
        return {viewer: {NOTES_OPTION: mode} for viewer, mode in self._modes.items()}

    def set_options(self, options: ViewerOptions) -> None:
        """The saved choices of the work, without notifying."""
        self._modes = {viewer: values[NOTES_OPTION] for viewer, values in options.items()
                       if viewer in NOTES_VIEWERS and values.get(NOTES_OPTION) in (NOTES_OWN, *NOTES_MODES)
                       and values[NOTES_OPTION] != default_notes_mode(viewer)}
        for viewer in self.widgets:
            self._apply(viewer)

    def choose(self, viewer: str, mode: str) -> None:
        if mode == self.mode(viewer):
            self.widgets[viewer].show_mode(mode)
            return
        if mode != default_notes_mode(viewer):
            self._modes[viewer] = mode
        else:
            self._modes.pop(viewer, None)
        self._apply(viewer)
        self.options_changed.emit()

    def cycle(self, viewer: str) -> None:
        """Moves to the next one: its own representation, Scroll, Falling and its own representation again."""
        order = (NOTES_OWN, *NOTES_MODES)
        self.choose(viewer, order[(order.index(self.mode(viewer)) + 1) % len(order)])

    def _apply(self, viewer: str) -> None:
        mode = self.mode(viewer)
        self.widgets[viewer].show_mode(mode)
        self.canvases[viewer].set_notes_mode(mode)
        self.mode_applied.emit(viewer, mode)

    def viewer_of(self, widget: QWidget | None, is_shown: Callable[[str], bool]) -> str:
        """The viewer a widget belongs to (the focused one or the one under the cursor), or "" if none."""
        while widget is not None:
            for viewer, canvas in self.canvases.items():
                if widget is canvas and is_shown(viewer):
                    return viewer
            widget = widget.parentWidget()
        return ""
