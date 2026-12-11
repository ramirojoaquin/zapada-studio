"""La elección de Notas por visor (VIS-28): el control, su ciclo, lo que se guarda en view.json y a quién pertenece
un widget."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.viewers.notes_modes import OWN_LABELS, NotesModeOptions, NotesModes
from zapada.works.view_state import NOTES_MODES, NOTES_OPTION, NOTES_OWN, NOTES_VIEWERS


class Canvas(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.notes_mode = NOTES_OWN

    def set_notes_mode(self, mode: str) -> None:
        self.notes_mode = mode


@pytest.fixture
def family():
    QApplication.instance() or QApplication([])
    viewers = ("woodwind", "drum-kit")
    widgets = {viewer: NotesModeOptions(viewer) for viewer in viewers}
    canvases = {viewer: Canvas() for viewer in viewers}
    modes = NotesModes(widgets, canvases)
    return modes, widgets, canvases


def test_every_viewer_with_pitches_has_its_own_label():
    assert set(OWN_LABELS) == set(NOTES_VIEWERS)


def test_the_control_has_the_3_options_and_the_current_one():
    QApplication.instance() or QApplication([])
    widget = NotesModeOptions("guitar")
    assert [widget.control.button(key) is not None for key in (NOTES_OWN, *NOTES_MODES)] == [True] * 3
    widget.show_mode("falling")
    assert widget.control.current() == "falling"


def test_by_default_it_is_the_own_representation_and_nothing_is_saved(family):
    modes, _, canvases = family
    assert modes.mode("woodwind") == NOTES_OWN and modes.options() == {}
    assert canvases["woodwind"].notes_mode == NOTES_OWN


def test_choosing_gives_the_mode_to_the_canvas_notifies_and_is_saved(family):
    modes, widgets, canvases = family
    changes = []
    modes.options_changed.connect(lambda: changes.append(1))
    modes.choose("woodwind", "scroll")
    assert canvases["woodwind"].notes_mode == "scroll" and widgets["woodwind"].control.current() == "scroll"
    assert modes.options() == {"woodwind": {NOTES_OPTION: "scroll"}} and len(changes) == 1
    modes.choose("woodwind", "scroll")
    assert len(changes) == 1
    modes.choose("woodwind", NOTES_OWN)
    assert modes.options() == {} and canvases["woodwind"].notes_mode == NOTES_OWN and len(changes) == 2


def test_the_control_chooses_by_the_viewer(family):
    _, widgets, canvases = family
    widgets["drum-kit"].mode_chosen.emit("falling")
    assert canvases["drum-kit"].notes_mode == "falling" and canvases["woodwind"].notes_mode == NOTES_OWN


def test_the_cycle_goes_through_own_scroll_falling_and_back(family):
    modes, _, _ = family
    seen = []
    for _ in range(4):
        modes.cycle("woodwind")
        seen.append(modes.mode("woodwind"))
    assert seen == ["scroll", "falling", NOTES_OWN, "scroll"]


def test_set_options_applies_what_was_saved_without_notifying_and_discards_the_invalid(family):
    modes, _, canvases = family
    changes = []
    modes.options_changed.connect(lambda: changes.append(1))
    modes.set_options({"woodwind": {NOTES_OPTION: "falling"}, "drum-kit": {NOTES_OPTION: "invalido"},
                       "desconocido": {NOTES_OPTION: "scroll"}})
    assert canvases["woodwind"].notes_mode == "falling" and canvases["drum-kit"].notes_mode == NOTES_OWN
    assert modes.options() == {"woodwind": {NOTES_OPTION: "falling"}} and not changes
    modes.set_options({})
    assert canvases["woodwind"].notes_mode == NOTES_OWN


def test_viewer_of_finds_the_viewer_of_the_widget_or_of_its_parent(family):
    modes, _, canvases = family
    child = QWidget(canvases["drum-kit"])
    assert modes.viewer_of(canvases["woodwind"], lambda viewer: True) == "woodwind"
    assert modes.viewer_of(child, lambda viewer: True) == "drum-kit"
    assert modes.viewer_of(child, lambda viewer: viewer != "drum-kit") == ""
    assert modes.viewer_of(None, lambda viewer: True) == "" and modes.viewer_of(QWidget(), lambda v: True) == ""
