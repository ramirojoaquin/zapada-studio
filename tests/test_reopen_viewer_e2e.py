"""Reopening a work always shows the multitrack, never a viewer. With real clicks on the whole window: the viewer and
the option left behind are not restored on the stage, but they are as left when the viewer is opened again."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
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
    window,  # noqa: F401  (fixture)
)
from ui_clicks import reveal

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")
CONTROL = Qt.KeyboardModifier.ControlModifier
BASS_VIEWER = "bass-4-string"


def saved_labels(root) -> str:
    options = read_view_file(root / "Transcription" / VIEW_FILE_NAME).viewer_options
    return options.get(BASS_VIEWER, {}).get("labels", "")


def leave_the_bass_viewer_with_note_labels(qtbot, window, root) -> None:
    """Opens the bass from its lane, picks note names on its labels and goes back to the library."""
    QTest.mouseDClick(multitrack(window).canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 5.0))
    assert window.work_view.stage.shown_viewers()[0] == BASS_VIEWER
    options = window.work_view.stage.strings.option_widgets[BASS_VIEWER]
    notes = options.labels_control.button("notes")
    reveal(notes)
    click(notes)
    qtbot.waitUntil(lambda: saved_labels(root) == "notes", timeout=3000)
    window.show_library()
    assert not window.work_view.isVisible()


def assert_the_multitrack_shows_without_a_viewer(window) -> None:
    view = window.work_view
    assert multitrack(window).isVisible() and not multitrack(window).canvas.is_strip
    assert not view.stage.isVisible() and view.requested_part_track == "" and not view.is_part_open()


def test_the_first_opening_of_a_band_work_is_the_multitrack(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    assert_the_multitrack_shows_without_a_viewer(window)


def test_reopening_shows_the_multitrack_and_the_viewer_comes_back_as_left(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    leave_the_bass_viewer_with_note_labels(qtbot, window, band_work)

    open_band_work(qtbot, window, band_work)
    assert_the_multitrack_shows_without_a_viewer(window)

    QTest.mouseDClick(multitrack(window).canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 5.0))
    view = window.work_view
    assert view.stage.isVisible() and view.stage.shown_viewers()[0] == BASS_VIEWER
    assert view.stage.strings.option_widgets[BASS_VIEWER].labels_control.current() == "notes"
    assert bar(window).part_button.text() == "Bass"


def test_a_viewer_left_by_the_shortcut_does_not_come_back_on_the_stage(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    press_shortcut(window, Qt.Key.Key_5, CONTROL)
    assert window.work_view.stage.isVisible()
    window.show_library()
    open_band_work(qtbot, window, band_work)
    assert_the_multitrack_shows_without_a_viewer(window)


def test_starting_the_app_again_restores_the_last_work_in_the_multitrack(qtbot, window, band_work, tmp_path):
    open_band_work(qtbot, window, band_work)
    leave_the_bass_viewer_with_note_labels(qtbot, window, band_work)
    open_band_work(qtbot, window, band_work)
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    second = main_window.MainWindow(settings)
    qtbot.addWidget(second)
    second.resize(1600, 1000)
    second.show()
    try:
        open_band_work(qtbot, second, band_work)
        assert_the_multitrack_shows_without_a_viewer(second)
    finally:
        for job in list(second.queue.jobs):
            second.queue.cancel(job)
        second.work_view.mix.popover.hide()
        second.work_view.shutdown()
