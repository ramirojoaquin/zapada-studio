"""The multitrack ruler with real clicks: buttons of the empty chord and section rows, menu of the Chords label,
annotations on the ruler and chord sheet in Spanish. The engines do not run: the step launcher is replaced."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMenu
from test_chord_sheet_e2e import open_sheet
from test_harmony_e2e import LEFT, NO_MODIFIER, chord_texts, enqueued_stages, write_harmony_files  # noqa: F401
from test_multitrack_e2e import band_work, multitrack, open_band_work, paint, window  # noqa: F401

from zapada.app.i18n import install_language
from zapada.app.mixer.multitrack_canvas import CHORDS_ROW_KEY, SECTIONS_ROW_KEY
from zapada.app.mixer.multitrack_section import harmony_status_text
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work.annotations_panel import AnnotationDialog
from zapada.works.stages import CHORDS_STAGE, STRUCTURE_STAGE

pytestmark = pytest.mark.usefixtures("process_pool")


def button_center(window, key: str) -> QPoint:
    paint(window)
    rect = next(rect for rect, button_key in multitrack(window).canvas.button_rects() if button_key == key)
    return rect.center().toPoint()


def test_the_empty_chord_row_has_a_button_that_enqueues_the_chord_reading(qtbot, window, band_work, enqueued_stages):
    open_band_work(qtbot, window, band_work)
    assert multitrack(window).canvas.chords == []
    QTest.mouseClick(multitrack(window).canvas, LEFT, NO_MODIFIER, button_center(window, CHORDS_ROW_KEY))
    assert enqueued_stages == [CHORDS_STAGE]


def test_the_empty_sections_row_has_a_button_that_enqueues_the_sections(qtbot, window, band_work, enqueued_stages):
    open_band_work(qtbot, window, band_work)
    QTest.mouseClick(multitrack(window).canvas, LEFT, NO_MODIFIER, button_center(window, SECTIONS_ROW_KEY))
    assert enqueued_stages[-1] == STRUCTURE_STAGE


def test_with_chords_the_row_has_no_button(qtbot, window, band_work):
    write_harmony_files(band_work)
    open_band_work(qtbot, window, band_work)
    paint(window)
    keys = {key for _rect, key in multitrack(window).canvas.button_rects()}
    assert CHORDS_ROW_KEY not in keys and SECTIONS_ROW_KEY not in keys


def test_the_chords_corner_menu_changes_the_written_style(qtbot, window, band_work):
    write_harmony_files(band_work)
    open_band_work(qtbot, window, band_work)
    view = multitrack(window)
    assert chord_texts(window) == ["C", "Am", "F", "G"]
    QTest.mouseClick(view.corner_chords.menu_button, LEFT, NO_MODIFIER)
    qtbot.waitUntil(view.chords_menu.isVisible, timeout=3000)
    action_center = view.chords_menu.actionGeometry(view.chord_style_actions["degrees"]).center()
    QTest.mouseClick(view.chords_menu, LEFT, NO_MODIFIER, action_center)
    qtbot.waitUntil(lambda: chord_texts(window) == ["I", "vi", "IV", "V"], timeout=3000)
    assert window.work_view.view_settings.chord_style == "degrees"


def test_right_clicking_the_ruler_offers_to_add_an_annotation(qtbot, window, band_work, monkeypatch):
    """A real mouse delivers the right click and, after it, a QContextMenuEvent: only 1 menu must show."""
    open_band_work(qtbot, window, band_work)
    canvas = multitrack(window).canvas
    opened: list[AnnotationDialog] = []

    def reject_dialog(dialog: AnnotationDialog) -> QDialog.DialogCode:
        opened.append(dialog)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(AnnotationDialog, "exec", reject_dialog)
    menus: list[QMenu] = []
    original_popup = QMenu.popup
    monkeypatch.setattr(QMenu, "popup", lambda menu, *args: (menus.append(menu), original_popup(menu, *args))[1])
    point = QPoint(round(canvas.x_of(6.0)), 8)
    expected_time = canvas._snapped(canvas.time_at(point.x()), Qt.KeyboardModifier.NoModifier)
    requested: list[float] = []
    canvas.annotation_add_requested.connect(requested.append)
    QTest.mousePress(canvas, Qt.MouseButton.RightButton, NO_MODIFIER, point)
    QApplication.sendEvent(canvas, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, canvas.mapToGlobal(point)))
    QTest.mouseRelease(canvas, Qt.MouseButton.RightButton, NO_MODIFIER, point)
    qtbot.waitUntil(lambda: canvas.ruler_menu is not None and canvas.ruler_menu.isVisible(), timeout=3000)
    assert len(menus) == 1
    menu = canvas.ruler_menu
    assert [action.text() for action in menu.actions()] == ["Add an annotation here"]
    QTest.mouseClick(menu, LEFT, NO_MODIFIER, menu.actionGeometry(menu.actions()[0]).center())
    qtbot.waitUntil(lambda: len(opened) == 1, timeout=3000)
    assert requested == [expected_time]


def test_the_ruler_menu_does_not_open_below_the_ruler(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    canvas = multitrack(window).canvas
    point = QPoint(round(canvas.x_of(6.0)), round(canvas.ruler_height()) + 20)
    QApplication.sendEvent(canvas, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, canvas.mapToGlobal(point)))
    assert canvas.ruler_menu is None


def test_the_sheet_names_the_key_in_spanish(qtbot, window, band_work):
    install_language("es")
    try:
        dialog = open_sheet(qtbot, window, band_work)
        assert "Do mayor" in dialog.title_label.text() or "Do mayor" in dialog.text_of_sheet()
    finally:
        install_language("en")


def test_the_status_of_a_job_in_an_empty_row_says_queued_then_the_progress():
    queued = SimpleNamespace(status=JobStatus.QUEUED, overall_fraction=lambda: None)
    running = SimpleNamespace(status=JobStatus.RUNNING, overall_fraction=lambda: 0.42)
    assert harmony_status_text(CHORDS_STAGE, queued) == "Chords queued"
    assert harmony_status_text(STRUCTURE_STAGE, queued) == "Sections queued"
    assert harmony_status_text(CHORDS_STAGE, running) == "Reading chords... 42%"
    assert harmony_status_text(STRUCTURE_STAGE, running) == "Finding sections... 42%"


def test_opening_the_staff_in_notes_does_not_widen_the_window(qtbot, window, band_work):
    window.resize(1500, 900)
    open_band_work(qtbot, window, band_work)
    window.work_view.stage_slots.show_viewer("staff")
    qtbot.waitUntil(lambda: window.work_view.stage.is_viewer_shown("staff"), timeout=5000)
    # The staff bar compacts once the layout settles, in a later turn of the event loop: wait for that and not for a
    # fixed time, which a loaded machine outlasts.
    staff_bar = window.work_view.stage.panes["staff"].bar
    qtbot.waitUntil(lambda: staff_bar.minimumWidth() <= staff_bar.width(), timeout=5000)
    assert window.width() == 1500
