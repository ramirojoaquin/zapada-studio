"""Polish of dialogs, docked mixer, Settings, library and import (package D of the interface audit),
with real clicks: nothing clipped, nothing raw, the EQ legible and with state, the metronome in the dock and the queue
with progress."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QLabel
from test_import_queue_e2e import check_result, drive_dialog, fake_site, search_and_wait  # noqa: F401
from test_import_queue_e2e import window as import_window  # noqa: F401
from test_lyrics_sources_e2e import lrclib_server  # noqa: F401
from test_mix_ui_e2e import catalog, click, make_band_work, open_work, right_click  # noqa: F401
from test_mix_ui_e2e import window as fake_player_window  # noqa: F401
from test_mixer_e2e import band_work, open_band_work, open_mixer, strip, window  # noqa: F401

from zapada.app.dialogs.audio_export_dialog import AudioExportDialog
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.i18n import install_language
from zapada.app.library.import_search import looks_like_url
from zapada.app.library.library_view import LibraryView
from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.ui.controls import ElidedLabel
from zapada.app.ui.data_names import track_name

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier


def test_track_name_uses_the_catalog_name_and_never_the_raw_id():
    install_language("es")
    try:
        assert track_name("lead-vocal") == "Voz principal"
        assert track_name("piano") != "piano"
        assert track_name("some_new_track") == "Some new track"
    finally:
        install_language("en")


@pytest.mark.parametrize("text, expected", [
    ("https://www.youtube.com/watch?v=abc", True),
    ("  http://example.com/x ", True),
    ("bach prelude", False),
    ("", False),
])
def test_looks_like_url_tells_an_address_from_a_search(text, expected):
    assert looks_like_url(text) is expected


def test_the_eq_popover_opens_and_no_knob_is_narrower_than_its_label(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "piano")
    click(tile.eq_button)
    qtbot.waitUntil(tile.eq_popover.isVisible, timeout=3000)
    for knob in tile.eq_knobs.values():
        label = knob._label()
        assert knob.width() >= knob.fontMetrics().horizontalAdvance(label), label


def test_changing_an_eq_knob_marks_the_button_active_and_right_click_leaves_it_flat(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "piano")
    click(tile.eq_button)
    qtbot.waitUntil(tile.eq_popover.isVisible, timeout=3000)
    assert not tile.eq_button.property("active")
    knob = tile.eq_knobs["low"]
    QTest.mouseClick(knob, LEFT, NO_MODIFIER, QPoint(round(knob._x_of(6.0)), knob.height() // 2))
    assert tile.eq_button.property("active") is True
    right_click(tile.eq_button)
    assert not tile.eq_button.property("active")


def test_the_docked_mixer_shows_the_metronome_column_and_its_switch_turns_the_click_on(
        qtbot, fake_player_window, tmp_path):
    open_work(qtbot, fake_player_window, make_band_work(tmp_path / "obra"))
    click(fake_player_window.work_view.multitrack.view.mixer_chip)
    dock = fake_player_window.work_view.multitrack.dock
    qtbot.waitUntil(dock.isVisible, timeout=3000)
    assert dock.click_column.isVisible()
    switch = dock.click_strip.power_button
    click(switch)
    assert switch.isChecked()
    assert fake_player_window.work_view.mix.player.click_settings().is_enabled


def test_export_audio_lists_the_tracks_with_their_catalog_name(qtbot, tmp_path):
    from test_audio_export_dialog import make_context

    install_language("es")
    try:
        dialog = AudioExportDialog(make_context(tmp_path, tracks=("lead-vocal", "bass")))
        qtbot.addWidget(dialog)
        names = [check.text() for check in dialog.findChildren(QCheckBox)]
        assert "Voz principal" in names
        assert not any("lead-vocal" in name for name in names)
    finally:
        install_language("en")


def test_export_video_elides_no_text(qtbot, window, tmp_path):
    from test_export_dialog_e2e import open_dialog_from_work_panel
    from video_work import make_video_work

    work = make_video_work(tmp_path / "obra", 3.0, with_video=True, stage="transcription")
    window.open_work(work.root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    dialog = open_dialog_from_work_panel(qtbot, window)
    for label in dialog.findChildren(ElidedLabel):
        if label.isVisible():
            assert label.fontMetrics().horizontalAdvance(label.text()) <= label.width(), label.text()


def test_lrclib_brings_the_title_of_the_work(qtbot, fake_player_window, tmp_path, lrclib_server):
    open_work(qtbot, fake_player_window, make_band_work(tmp_path / "obra"))
    fake_player_window.work_view.search_lyrics_online()
    dialog = fake_player_window.work_view.search_dialog
    qtbot.waitUntil(dialog.isVisible)
    assert dialog.title_edit.text() == "Banda de prueba"
    assert not dialog.results.isVisible()
    dialog.reject()


def test_no_label_is_cut_in_settings(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()
    for label in dialog.findChildren(QLabel):
        if label.isVisible() and label.text() and not label.wordWrap():
            assert label.width() >= label.minimumSizeHint().width(), label.text()


def test_a_click_on_a_results_row_marks_it(qtbot, import_window, fake_site):
    dialog = NewWorkDialog("", True)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.search_panel.search_edit.isVisible()
    assert dialog.search_panel.search_edit.placeholderText() == "Search YouTube or paste a URL"
    search_and_wait(dialog, qtbot, "bach")
    results = dialog.search_panel.results
    rect = results.visualItemRect(results.item(0))
    QTest.mouseClick(results.viewport(), LEFT, NO_MODIFIER, QPoint(rect.right() - 20, rect.center().y()))
    assert dialog.search_panel.selected_label.text() == "1 of 3 selected"


def test_the_import_queue_shows_the_progress_of_the_running_import(qtbot, import_window, fake_site):
    def steps(dialog):
        dialog.source_edit.setText("https://soundcloud.com/artista-ejemplo/sets/album-ejemplo")
        click(dialog.search_panel.list_button)
        qtbot.waitUntil(lambda: dialog.search_panel.results.count() == 5, timeout=5000)
        check_result(dialog, 0)
        check_result(dialog, 2)

    drive_dialog(import_window, qtbot, steps)
    session = import_window.tasks.sessions[0]
    queue_strip = import_window.jobs_panel.import_queue
    assert queue_strip.progress_track is not None
    session.overall_fraction = lambda: 0.4
    session.changed.emit()
    assert queue_strip.progress_label.text() == "40%"


def test_the_empty_library_offers_the_new_work_and_open_local_buttons(qtbot):
    library = LibraryView()
    qtbot.addWidget(library)
    library.resize(1200, 800)
    library.show()
    library._on_works_found([])
    assert library.empty_buttons.isVisible()
    requested: list[str] = []
    library.new_from_url_requested.connect(lambda: requested.append("new"))
    library.open_local_requested.connect(lambda: requested.append("local"))
    assert library.empty_new_button.text() == "New work"
    click(library.empty_new_button)
    click(library.empty_local_button)
    assert requested == ["new", "local"]
