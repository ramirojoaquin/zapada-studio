"""Renaming a track with real clicks and keys on the main window, from the row of the Tracks panel and from the label
of a multitrack lane: a double click (or Rename in the menu) opens the editor, typing shows the suggestions with their
icons, a click on one renames the track to that instrument everywhere, a text of one's own changes only the name,
Escape cancels and "Restore the original name" gives the track its own name back. Each step checks the panel row, the
lane label and what work.json keeps."""
from __future__ import annotations

from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_curated_tracks_e2e import choose_menu_action, rows
from test_family_split_e2e import window  # noqa: F401
from test_lane_split_e2e import choose_lane_action
from test_mix_integration_e2e import SECONDS, TONES, open_band_work, open_tracks_panel
from test_mix_ui_e2e import click

from zapada.app.mixer.track_name_editor import TrackNameEditor
from zapada.works.track_names import TrackName, read_track_names
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

TRACK = "bass"
RENAME, RESTORE = "Rename", "Restore the original name"


@pytest.fixture
def band_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    return make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="band-rename").root


def lane_header(window):
    return window.work_view.multitrack.view.headers[TRACK]


def row_name(window) -> str:
    return rows(window)[TRACK].name_label.text()


def lane_name(window) -> str:
    return lane_header(window).name_label.text()


def double_click(widget) -> None:
    QTest.mouseDClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, widget.rect().center())


def type_in(qtbot, editor: TrackNameEditor, text: str) -> None:
    """Types into the open editor. The offscreen platform has no window manager to give the main window back its
    activation when a menu closes, so the test does it."""
    if not editor.window().isActiveWindow():
        editor.window().activateWindow()
    qtbot.waitUntil(editor.hasFocus, timeout=2000)
    QTest.keyClicks(editor, text)


def click_suggestion(qtbot, editor: TrackNameEditor, instrument_id: str) -> None:
    """Clicks the suggestion of the instrument in the open list, like a person."""
    qtbot.waitUntil(editor.is_suggesting, timeout=2000)
    popup = editor.completer.popup()
    row = editor.suggestions().index(instrument_id)
    index = popup.model().index(row, 0)
    popup.scrollTo(index)
    QTest.mouseClick(popup.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     popup.visualRect(index).center())


def wait_for_names(qtbot, window, root: Path, text: str, stored: dict) -> None:
    qtbot.waitUntil(lambda: row_name(window) == text and lane_name(window) == text, timeout=15000)
    assert read_track_names(WorkPaths(root)) == stored


def test_rename_from_the_panel_row_with_a_suggestion_free_text_escape_and_restore(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_tracks_panel(window)
    original = row_name(window)
    assert lane_name(window) == original

    # A double click on the name, "conga" typed, and a click on the suggestion with its icon.
    double_click(rows(window)[TRACK].name_label)
    editor = rows(window)[TRACK].name_editor
    assert editor is not None and editor.selectedText() == original
    type_in(qtbot, editor, "conga")
    qtbot.waitUntil(editor.is_suggesting, timeout=2000)
    assert editor.suggestions() == ["congas"]
    assert not editor.model.item(0).icon().isNull()
    click_suggestion(qtbot, editor, "congas")
    wait_for_names(qtbot, window, band_work, "Congas", {TRACK: TrackName("Congas", "congas")})
    assert rows(window)[TRACK].name_editor is None

    # A name of one's own from the menu: only the text changes.
    choose_menu_action(qtbot, window, TRACK, RENAME)
    qtbot.waitUntil(lambda: rows(window)[TRACK].name_editor is not None, timeout=2000)
    editor = rows(window)[TRACK].name_editor
    type_in(qtbot, editor, "Shaker de semillas")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    wait_for_names(qtbot, window, band_work, "Shaker de semillas", {TRACK: TrackName("Shaker de semillas")})

    # Escape with the list open cancels: nothing changes.
    double_click(rows(window)[TRACK].name_label)
    editor = rows(window)[TRACK].name_editor
    type_in(qtbot, editor, "flu")
    qtbot.waitUntil(editor.is_suggesting, timeout=2000)
    QTest.keyClick(editor.completer.popup(), Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: rows(window)[TRACK].name_editor is None, timeout=2000)
    assert not editor.is_suggesting()
    wait_for_names(qtbot, window, band_work, "Shaker de semillas", {TRACK: TrackName("Shaker de semillas")})

    # The menu gives the track its own name back.
    choose_menu_action(qtbot, window, TRACK, RESTORE)
    wait_for_names(qtbot, window, band_work, original, {})
    click(rows(window)[TRACK].options_button)
    menu = window.work_view.mix.panel.options_menu
    qtbot.waitUntil(menu.isVisible, timeout=2000)
    assert RESTORE not in [action.text() for action in menu.actions()]
    menu.hide()


def test_rename_from_the_multitrack_lane_label(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_tracks_panel(window)
    original = lane_name(window)

    # A double click on the lane's name; the arrows and Enter choose a suggestion.
    double_click(lane_header(window).name_label)
    editor = lane_header(window).name_editor
    assert editor is not None
    type_in(qtbot, editor, "flaut")
    assert editor.suggestions() == []
    QTest.keyClick(editor, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: lane_header(window).name_editor is None, timeout=2000)
    assert lane_name(window) == original

    double_click(lane_header(window).name_label)
    editor = lane_header(window).name_editor
    type_in(qtbot, editor, "flute")
    qtbot.waitUntil(editor.is_suggesting, timeout=2000)
    assert editor.suggestions()[0] == "flute"
    click_suggestion(qtbot, editor, "flute")
    wait_for_names(qtbot, window, band_work, "Flute", {TRACK: TrackName("Flute", "flute")})

    # From the lane menu: a name of one's own, then the original back.
    choose_lane_action(qtbot, window, TRACK, RENAME)
    qtbot.waitUntil(lambda: lane_header(window).name_editor is not None, timeout=2000)
    editor = lane_header(window).name_editor
    type_in(qtbot, editor, "Quena del abuelo")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    wait_for_names(qtbot, window, band_work, "Quena del abuelo", {TRACK: TrackName("Quena del abuelo")})
    choose_lane_action(qtbot, window, TRACK, RESTORE)
    wait_for_names(qtbot, window, band_work, original, {})
