"""Visores de botones con clics reales sobre la ventana entera (VIS-23, VIS-27): la tablatura del bandoneón, los
anillos de aproximación, el acordeón de botones con su sistema (C o B) y sus filas (3 o 5), el clic en el carril que
busca, la rueda que acerca y el clic derecho que devuelve cada opción a su valor.

Usa la ventana, la obra sintética de banda y los clics de test_stage_e2e (reproductor doble, sin audio ni modelos)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_fingering_viewers_e2e import SAX_NOTES, make_sax_work, right_click
from test_stage_e2e import (  # noqa: F401 (las fixtures se usan por nombre)
    bar,
    click,
    click_in_popup,
    click_menu_action,
    english,
    make_band_work,
    open_part_menu,
    open_work_in_part,
    process_pool,
    window,
)

from zapada.app.viewers.winds.fingering_lines import OPTION_RINGS, OPTION_ROWS, OPTION_SYSTEM, RINGS_ON
from zapada.app.work.view_state import VIEW_FILE_NAME, read_view_file


def open_button_viewer(qtbot, window, viewer: str, root: Path):
    open_work_in_part(qtbot, window, root)
    view = window.work_view
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["other"])
    click(bar(window, "piano").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    click_menu_action(qtbot, viewer_menu, viewer_menu.action_for(viewer))
    qtbot.waitUntil(lambda: len(view.fingering.line(viewer)) == len(SAX_NOTES), timeout=15000)
    return view, view.fingering.canvases[viewer]


def click_lane(canvas) -> None:
    lane = canvas.lane_rect()
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(int(lane.center().x()), int(lane.center().y())))


def test_el_bandoneon_tiene_tablatura_y_anillos_con_clic_real(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "banda")
    view, canvas = open_button_viewer(qtbot, window, "bandoneon", root)
    assert canvas.time_lane is not None and canvas.isVisible()
    options = view.fingering.option_widgets["bandoneon"]
    assert not options.rings_chip.isChecked() and not canvas.show_rings
    click(options.rings_chip)
    assert options.rings_chip.isChecked()
    assert view.fingering.options() == {"bandoneon": {OPTION_RINGS: RINGS_ON}}
    right_click(options.rings_chip)
    assert not options.rings_chip.isChecked()
    assert view.fingering.options() == {}

    seeks: list[float] = []
    canvas.seek_requested.connect(seeks.append)
    click_lane(canvas)
    assert len(seeks) == 1 and seeks[0] >= 0.0
    before = canvas.window_seconds
    center = QPointF(canvas.lane_rect().center())
    QApplication.sendEvent(canvas, QWheelEvent(center, center, QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                                               Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    assert canvas.window_seconds != before


def test_el_acordeon_de_botones_cambia_de_sistema_y_filas_y_guarda_las_opciones(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "banda")
    view, canvas = open_button_viewer(qtbot, window, "button-accordion", root)
    options = view.fingering.option_widgets["button-accordion"]
    context = view.fingering.context("button-accordion")
    assert context.system == "C" and context.row_count == 5
    click(options.system_control.button("B"))
    qtbot.waitUntil(lambda: view.fingering.context("button-accordion").system == "B", timeout=15000)
    click(options.rows_control.button("3"))
    qtbot.waitUntil(lambda: view.fingering.context("button-accordion").row_count == 3, timeout=15000)
    steps = view.fingering.line("button-accordion").steps
    assert all(note.button.row <= 3 for step in steps for note in step.notes)
    click(options.rings_chip)
    view_file = root / "Transcripcion" / VIEW_FILE_NAME
    assert read_view_file(view_file).viewer_options == {
        "button-accordion": {OPTION_SYSTEM: "B", OPTION_ROWS: "3", OPTION_RINGS: RINGS_ON}}
    view.fingering.choose_accordion("system", "C")
    assert view.fingering.accordion_choice("system") == "C"
    view.fingering.toggle_rings(("button-accordion",))
    assert not view.fingering.is_rings_on(("button-accordion",))
    right_click(options.system_control)
    right_click(options.rows_control)
    qtbot.waitUntil(lambda: view.fingering.context("button-accordion").row_count == 5, timeout=15000)
    assert view.fingering.context("button-accordion").system == "C"
    assert read_view_file(view_file).viewer_options == {}
    seeks: list[float] = []
    canvas.seek_requested.connect(seeks.append)
    click_lane(canvas)
    assert len(seeks) == 1
