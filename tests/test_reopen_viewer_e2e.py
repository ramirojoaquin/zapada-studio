"""Reopening a work shows what the user left: the multitrack opens only the first time. With real clicks on the whole
window, the viewer and the part chosen come back after going to the library, and so does the multitrack when that is
where the user left."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from test_curation_palette_e2e import run_from_palette
from test_mix_ui_e2e import click, press_shortcut
from test_multitrack_e2e import (
    LEFT,
    NO_MODIFIER,
    band_work,  # noqa: F401  (fixture)
    bar,
    english,  # noqa: F401  (fixture)
    lane_point,
    multitrack,
    open_band_work,
    saved_open_part,
    window,  # noqa: F401  (fixture)
)

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.works.view_state import VIEW_FILE_NAME, StageSlot, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")
CONTROL = Qt.KeyboardModifier.ControlModifier


def saved_slots(root):
    return read_view_file(root / "Transcription" / VIEW_FILE_NAME).stage_slots


def test_the_first_opening_of_a_band_work_is_the_multitrack(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    assert multitrack(window).isVisible() and not view.stage.isVisible() and view.requested_part_track == ""


def test_the_viewer_and_part_left_open_come_back_after_the_library(qtbot, window, band_work):
    root = band_work
    open_band_work(qtbot, window, root)
    view = window.work_view
    QTest.mouseDClick(multitrack(window).canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 5.0))
    click(bar(window).viewer_button)
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    click(menu, menu.actionGeometry(menu.action_for("roll")).center())
    click(bar(window).split_button)
    assert len(view.stage.slots) == 2
    expected = tuple(view.stage.slots)
    qtbot.waitUntil(lambda: saved_open_part(root) == "bass" and saved_slots(root) == expected, timeout=3000)

    window.show_library()
    assert not window.work_view.isVisible()
    open_band_work(qtbot, window, root)

    assert view.requested_part_track == "bass" and view.stage.isVisible()
    assert tuple(view.stage.slots) == expected and expected[0] == StageSlot("roll", "bass")
    assert multitrack(window).canvas.is_strip and bar(window).part_button.text() == "Bass"


def test_the_multitrack_left_open_comes_back_after_the_library(qtbot, window, band_work):
    root = band_work
    open_band_work(qtbot, window, root)
    view = window.work_view
    QTest.mouseDClick(multitrack(window).canvas, LEFT, NO_MODIFIER, lane_point(window, "piano", 5.0))
    qtbot.waitUntil(lambda: saved_open_part(root) == "piano", timeout=3000)
    click(bar(window).all_parts_button)
    qtbot.waitUntil(lambda: saved_open_part(root) == "", timeout=3000)

    window.show_library()
    open_band_work(qtbot, window, root)

    assert multitrack(window).isVisible() and not view.stage.isVisible() and not multitrack(window).canvas.is_strip
    assert view.requested_part_track == ""


def reopen_from_library(qtbot, window, root) -> None:
    qtbot.waitUntil(lambda: bool(read_view_file(root / "Transcription" / VIEW_FILE_NAME).stage_slots), timeout=3000)
    window.show_library()
    open_band_work(qtbot, window, root)


def assert_stage_shows(window, viewer: str, part: str) -> None:
    view = window.work_view
    assert view.stage.isVisible() and view.stage.shown_viewers()[0] == viewer
    assert view.requested_part_track == part and view.stage.slots[0].part == part


@pytest.mark.parametrize(("key", "viewer"), [(Qt.Key.Key_2, "piano"), (Qt.Key.Key_3, "piano"), (Qt.Key.Key_5, "piano"),
                                             (Qt.Key.Key_9, "piano")])
def test_a_viewer_shortcut_over_all_the_parts_opens_its_part_and_it_comes_back(qtbot, window, band_work, key, viewer):
    open_band_work(qtbot, window, band_work)
    press_shortcut(window, key, CONTROL)
    assert_stage_shows(window, viewer, "piano")
    qtbot.waitUntil(lambda: saved_open_part(band_work) == "piano", timeout=3000)
    reopen_from_library(qtbot, window, band_work)
    assert_stage_shows(window, viewer, "piano")


def test_the_viewer_menu_over_all_the_parts_opens_the_part_and_it_comes_back(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    press_shortcut(window, Qt.Key.Key_6, CONTROL)
    menu = window.work_view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    click(menu, menu.actionGeometry(menu.action_for("staff")).center())
    assert_stage_shows(window, "staff", "piano")
    qtbot.waitUntil(lambda: saved_open_part(band_work) == "piano", timeout=3000)
    reopen_from_library(qtbot, window, band_work)
    assert_stage_shows(window, "staff", "piano")


def test_a_viewer_from_the_command_palette_opens_its_part_and_it_comes_back(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    run_from_palette(window, "staff", "Show or hide the staff")
    assert_stage_shows(window, "piano", "piano")
    assert window.work_view.stage.shown_viewers() == ("piano", "staff")
    qtbot.waitUntil(lambda: saved_open_part(band_work) == "piano", timeout=3000)
    reopen_from_library(qtbot, window, band_work)
    assert_stage_shows(window, "piano", "piano")
    assert window.work_view.stage.shown_viewers() == ("piano", "staff")


def test_the_notes_button_of_the_tracks_panel_opens_the_part_and_it_comes_back(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    window.work_view.sidebar.show_page("tracks")
    click(window.work_view.mix.panel.rows["piano"].notes_button)
    assert_stage_shows(window, "piano", "piano")
    qtbot.waitUntil(lambda: saved_open_part(band_work) == "piano", timeout=3000)
    reopen_from_library(qtbot, window, band_work)
    assert_stage_shows(window, "piano", "piano")


def test_closing_the_app_in_a_viewer_and_starting_another_window_brings_the_viewer_back(
        qtbot, window, band_work, tmp_path):
    open_band_work(qtbot, window, band_work)
    QTest.mouseDClick(multitrack(window).canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 5.0))
    press_shortcut(window, Qt.Key.Key_5, CONTROL)
    qtbot.waitUntil(lambda: saved_open_part(band_work) == "bass", timeout=3000)
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    second = main_window.MainWindow(settings)
    qtbot.addWidget(second)
    second.resize(1600, 1000)
    second.show()
    try:
        open_band_work(qtbot, second, band_work)
        assert second.work_view.stage.isVisible() and second.work_view.requested_part_track == "bass"
        assert second.work_view.stage.shown_viewers() == ("bass-4-string", "staff")
    finally:
        for job in list(second.queue.jobs):
            second.queue.cancel(job)
        second.work_view.mix.popover.hide()
        second.work_view.shutdown()
