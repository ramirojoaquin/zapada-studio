"""La opción Notas de cada visor con alturas, con clics reales sobre la ventana entera (VIS-28): su representación,
el pianoroll Scroll o el Falling. Elegirla, buscar con un clic en el rollo, el zoom con la rueda, el clic derecho que
vuelve a la representación propia, que se guarde por obra y vuelva al reabrirla, y la batería cayendo hacia su kit.

Usa la ventana y la obra de la banda de test_song_viewers_e2e (reproductor doble, sin audio ni modelos)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_song_viewers_e2e import choose_part, choose_viewer, make_song_work, window  # noqa: F401
from test_stage_e2e import bar, english, open_work_in_part, process_pool  # noqa: F401 (fixtures autouse del módulo)

from zapada.works.view_state import VIEW_FILE_NAME, read_view_file

# El visor, la parte que lo alimenta y desde qué visor se llega a él (el escenario abre en el piano).
VIEWERS = (("roll", "piano"), ("tablature", "other"), ("guitar", "other"), ("woodwind", "other"),
           ("voice", "lead_vocals"), ("drum-kit", "drums"))
LEFT = Qt.MouseButton.LeftButton


def right_click(widget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def wheel(widget, delta: int) -> None:
    center = QPointF(widget.rect().center())
    event = QWheelEvent(center, widget.mapToGlobal(center), QPoint(0, 0), QPoint(0, delta),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


def click_to_seek(view, canvas) -> bool:
    """Hace clic en puntos del visor hasta que uno lleve la reproducción adelante: el rollo busca, el resto no."""
    width, height = canvas.width(), canvas.height()
    for fraction_y in (0.1, 0.3, 0.5, 0.7, 0.9):
        view.controller.seek(0.0)
        QTest.mouseClick(canvas, LEFT, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(width * 0.8), int(height * fraction_y)))
        if view.controller.clock.now() > 0.4:
            return True
    return False


def window_seconds(canvas) -> float:
    return canvas.window_seconds


def saved_notes(root) -> dict:
    return {viewer: values.get("notes") for viewer, values in
            read_view_file(root / "Transcripcion" / VIEW_FILE_NAME).viewer_options.items()}


def show_viewer(qtbot, window, viewer: str, part: str) -> None:
    stage = window.work_view.stage
    current = stage.shown_viewers()[0]
    choose_part(qtbot, window, current, part)
    current = stage.shown_viewers()[0]
    if current != viewer:
        choose_viewer(qtbot, window, current, viewer)
    assert stage.shown_viewers() == (viewer,)
    qtbot.waitUntil(lambda: stage.panes[viewer].isVisible() and stage.notes_modes.canvases[viewer].isVisible())
    QApplication.processEvents()


@pytest.mark.parametrize("viewer,part", VIEWERS)
def test_the_notes_option_switches_to_scroll_and_falling_seeks_zooms_and_is_saved(
        qtbot, window, tmp_path, viewer, part):
    root = make_song_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    show_viewer(qtbot, window, viewer, part)
    canvas, options = stage.notes_modes.canvases[viewer], stage.notes_options[viewer]
    assert options.isVisible() and options.control.current() == "" and canvas.notes_mode == ""
    assert [options.control.button(key).isVisible() for key in ("", "scroll", "falling")] == [True] * 3

    for mode in ("scroll", "falling"):
        QTest.mouseClick(options.control.button(mode), LEFT)
        assert canvas.notes_mode == mode and options.control.current() == mode
        qtbot.waitUntil(lambda mode=mode: saved_notes(root).get(viewer) == mode, timeout=5000)
        # Sin notas en el visor por llegar a hacer clic: el clic busca en el rollo; el zoom con la rueda acerca o aleja.
        assert click_to_seek(view, canvas), f"{viewer} {mode}"
        before = window_seconds(canvas)
        wheel(canvas, 120)
        assert window_seconds(canvas) < before, f"{viewer} {mode}"
        wheel(canvas, -120)
        assert window_seconds(canvas) == pytest.approx(before)

    right_click(options.control)
    assert canvas.notes_mode == "" and options.control.current() == ""
    qtbot.waitUntil(lambda: viewer not in saved_notes(root), timeout=5000)

    QTest.mouseClick(options.control.button("falling"), LEFT)
    qtbot.waitUntil(lambda: saved_notes(root).get(viewer) == "falling", timeout=5000)
    slots = stage.slots
    view.close_work()
    open_work_in_part(qtbot, window, root)
    assert stage.slots == slots and stage.shown_viewers() == (viewer,)
    assert canvas.notes_mode == "falling" and options.control.current() == "falling"


def test_the_v_key_cycles_the_focused_viewer_modes_and_the_palette_chooses_them(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    show_viewer(qtbot, window, "woodwind", "other")
    canvas = stage.notes_modes.canvases["woodwind"]
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    QTest.mouseClick(canvas, LEFT)
    assert QApplication.focusWidget() is canvas
    modes = []
    for _ in range(3):
        QTest.keyClick(canvas, Qt.Key.Key_V)
        modes.append(canvas.notes_mode)
    assert modes == ["scroll", "falling", ""]
    window.actions_by_id["notes_mode_falling"].trigger()
    assert canvas.notes_mode == "falling" and view.checked_state("notes_mode_falling") is True
    assert view.checked_state("notes_mode_scroll") is False
    window.actions_by_id["notes_mode_own"].trigger()
    assert canvas.notes_mode == "" and view.checked_state("notes_mode_own") is True


def test_the_drums_in_falling_have_a_column_per_piece_and_seek_by_height(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    show_viewer(qtbot, window, "drum-kit", "drums")
    drums = stage.drums
    QTest.mouseClick(stage.notes_options["drum-kit"].control.button("falling"), LEFT)
    assert drums.is_falling()
    columns = [drums.column_rect(lane) for lane in drums.shown_lanes()]
    assert all(column is not None and column.height() == pytest.approx(drums.hit_line_y()) for column in columns)
    assert columns[-1].right() == pytest.approx(drums.width())
    view.controller.seek(0.0)
    QTest.mouseClick(drums, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(columns[0].center().x().__int__(), 2))
    assert view.controller.clock.now() == pytest.approx(drums.lookahead(), abs=0.5)
    QTest.mouseClick(drums, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(5, int(drums.hit_line_y()) + 30))
    assert view.controller.clock.now() == pytest.approx(drums.lookahead(), abs=0.5)
