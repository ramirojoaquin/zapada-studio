"""La elección de Notas por visor (VIS-28): el control, su ciclo, lo que se guarda en view.json y a quién pertenece
un widget."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.viewers.notes_modes import OWN_LABELS, NotesModeOptions, NotesModes
from zapada.app.work.view_state import NOTES_MODES, NOTES_OPTION, NOTES_OWN, NOTES_VIEWERS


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


def test_todo_visor_con_alturas_tiene_su_rotulo_propio():
    assert set(OWN_LABELS) == set(NOTES_VIEWERS)


def test_el_control_tiene_las_3_opciones_y_la_actual():
    QApplication.instance() or QApplication([])
    widget = NotesModeOptions("guitar")
    assert [widget.control.button(key) is not None for key in (NOTES_OWN, *NOTES_MODES)] == [True] * 3
    widget.show_mode("falling")
    assert widget.control.current() == "falling"


def test_por_omision_es_la_representacion_propia_y_no_se_guarda_nada(family):
    modes, _, canvases = family
    assert modes.mode("woodwind") == NOTES_OWN and modes.options() == {}
    assert canvases["woodwind"].notes_mode == NOTES_OWN


def test_elegir_da_el_modo_al_lienzo_avisa_y_se_guarda(family):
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


def test_el_control_elige_por_el_visor(family):
    _, widgets, canvases = family
    widgets["drum-kit"].mode_chosen.emit("falling")
    assert canvases["drum-kit"].notes_mode == "falling" and canvases["woodwind"].notes_mode == NOTES_OWN


def test_el_ciclo_pasa_por_propia_scroll_falling_y_vuelve(family):
    modes, _, _ = family
    seen = []
    for _ in range(4):
        modes.cycle("woodwind")
        seen.append(modes.mode("woodwind"))
    assert seen == ["scroll", "falling", NOTES_OWN, "scroll"]


def test_set_options_aplica_lo_guardado_sin_avisar_y_descarta_lo_invalido(family):
    modes, _, canvases = family
    changes = []
    modes.options_changed.connect(lambda: changes.append(1))
    modes.set_options({"woodwind": {NOTES_OPTION: "falling"}, "drum-kit": {NOTES_OPTION: "invalido"},
                       "desconocido": {NOTES_OPTION: "scroll"}})
    assert canvases["woodwind"].notes_mode == "falling" and canvases["drum-kit"].notes_mode == NOTES_OWN
    assert modes.options() == {"woodwind": {NOTES_OPTION: "falling"}} and not changes
    modes.set_options({})
    assert canvases["woodwind"].notes_mode == NOTES_OWN


def test_viewer_of_encuentra_el_visor_del_widget_o_de_su_padre(family):
    modes, _, canvases = family
    child = QWidget(canvases["drum-kit"])
    assert modes.viewer_of(canvases["woodwind"], lambda viewer: True) == "woodwind"
    assert modes.viewer_of(child, lambda viewer: True) == "drum-kit"
    assert modes.viewer_of(child, lambda viewer: viewer != "drum-kit") == ""
    assert modes.viewer_of(None, lambda viewer: True) == "" and modes.viewer_of(QWidget(), lambda v: True) == ""
