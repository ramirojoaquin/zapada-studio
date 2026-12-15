"""The Export page of the sidebar and the order of the rail: every export button opens its dialog or starts its job
with a real click, Ctrl+E opens the page, and the Work panel has the merged LYRICS section and no Separate button."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu
from test_stage_e2e import click, make_band_work, open_work, window  # noqa: F401

from zapada.app.ui.panel_widgets import SwitchRow
from zapada.app.work.lyrics_section import LyricsSection


@pytest.fixture
def view(qtbot, window, tmp_path):
    window.resize(1500, 900)
    open_work(qtbot, window, make_band_work(tmp_path / "work"))
    return window.work_view


def open_export_page(view):
    click(view.sidebar._buttons["export"])
    assert view.sidebar.current_page() == "export"
    QApplication.processEvents()
    return view.export_panel


def test_the_rail_has_the_practice_panels_first_and_the_work_ones_last(view):
    assert view.sidebar.pages() == ("tracks", "loops", "markers", "annotations", "practice", "audio", "work", "export")
    tooltip = view.sidebar._buttons["export"].toolTip()
    assert "Export" in tooltip and "Ctrl+E" in tooltip


def test_the_rail_separates_the_practice_panels_from_the_work_ones(view):
    layout = view.sidebar._rail_layout
    widgets = [layout.itemAt(index).widget() for index in range(layout.count()) if layout.itemAt(index).widget()]
    names = [widget.objectName() or next(key for key, button in view.sidebar._buttons.items() if button is widget)
             for widget in widgets]
    assert names == ["tracks", "loops", "markers", "annotations", "practice", "audio", "RailSeparator", "work",
                     "export"]


def test_ctrl_e_opens_the_export_page(qtbot, view):
    assert view.sidebar.current_page() != "export"
    QTest.keyClick(view, Qt.Key.Key_E, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: view.sidebar.current_page() == "export")
    assert not view.sidebar.is_collapsed()


def test_the_export_page_has_a_full_width_button_for_each_export_and_the_audio_switch(qtbot, view):
    panel = open_export_page(view)
    buttons = [panel.export_video_button, panel.export_audio_button, panel.export_midi_button,
               panel.export_score_button, panel.chord_sheet_button, panel.export_package_button]
    layout = panel.layout()
    indexes = [layout.indexOf(button) for button in buttons]
    assert -1 not in indexes and indexes == sorted(indexes)
    assert layout.indexOf(panel.include_audio_check) == indexes[-1] + 1
    assert {button.width() for button in buttons} == {panel.layout().contentsRect().width()}
    assert isinstance(panel.include_audio_check, SwitchRow) and panel.is_audio_included()
    assert panel.include_audio_check.label.text() == "Include the audio"
    assert all(button.toolTip() for button in buttons)
    scroll = view.sidebar.stack.currentWidget()
    assert not scroll.horizontalScrollBar().isVisible()


def test_the_video_button_opens_its_dialog(qtbot, view):
    click(open_export_page(view).export_video_button)
    qtbot.waitUntil(lambda: view.export_dialog is not None and view.export_dialog.isVisible())
    view.export_dialog.reject()


def test_the_audio_button_opens_its_dialog(qtbot, view):
    click(open_export_page(view).export_audio_button)
    qtbot.waitUntil(lambda: view.audio_export_dialog is not None and view.audio_export_dialog.isVisible())
    view.audio_export_dialog.reject()


def test_the_midi_button_opens_its_dialog(qtbot, view):
    click(open_export_page(view).export_midi_button)
    qtbot.waitUntil(lambda: view.midi_export_dialog is not None and view.midi_export_dialog.isVisible())
    view.midi_export_dialog.reject()


def test_the_chord_sheet_button_opens_the_sheet(qtbot, view):
    panel = open_export_page(view)
    with qtbot.waitSignal(panel.chord_sheet_requested):
        click(panel.chord_sheet_button)
    assert view.chord_sheet_dialog is not None and view.chord_sheet_dialog.isVisible()
    view.close_chord_sheet()


@pytest.mark.parametrize("extension", ["pdf", "musicxml"])
def test_the_score_button_offers_pdf_and_musicxml(qtbot, view, monkeypatch, extension):
    panel = open_export_page(view)
    requested = []
    monkeypatch.setattr(view.score_actions, "export",
                        lambda root, title, score_format: requested.append(score_format.value))
    click(panel.export_score_button)
    menu: QMenu = panel.score_menu
    qtbot.waitUntil(menu.isVisible)
    assert [action.text() for action in menu.actions()] == ["PDF", "MusicXML"]
    action: QAction = next(candidate for candidate in menu.actions() if candidate.text().lower() == extension)
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     menu.actionGeometry(action).center())
    assert requested == [extension]


def test_the_package_button_asks_where_to_save_and_the_switch_says_whether_the_audio_goes(
        qtbot, window, view, monkeypatch):
    panel = open_export_page(view)
    asked = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        staticmethod(lambda *args, **kwargs: asked.append(args[2]) or ("", "")))
    click(panel.export_package_button)
    assert len(asked) == 1 and asked[0].endswith(".zapada")
    click(panel.include_audio_check.switch)
    assert not panel.is_audio_included()


def test_the_work_panel_has_the_merged_lyrics_section_and_no_separate_button(qtbot, view):
    click(view.sidebar._buttons["work"])
    panel = view.actions_panel
    assert not hasattr(panel, "separate_button")
    assert not hasattr(panel, "chord_sheet_button") and not hasattr(panel, "export_video_button")
    assert isinstance(panel.lyrics_section, LyricsSection)
    section = panel.lyrics_section
    assert section.title.text() == "LYRICS"
    assert section.language.parentWidget() is section and section.source.parentWidget() is section
    assert not hasattr(section.language, "title") and not hasattr(section.source, "title")
    titles = [label.text() for label in panel.findChildren(type(section.title)) if label.objectName() == "SectionTitle"]
    assert "LYRICS LANGUAGE" not in titles and "LYRICS SOURCE" not in titles
    assert titles.count("LYRICS") == 1
    assert section.source.edit_button.text() == "Edit lyrics..."


def test_the_work_panel_has_no_horizontal_scrollbar(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "work"))
    view = window.work_view
    click(view.sidebar._buttons["work"])
    qtbot.wait(300)
    assert not view.sidebar.stack.currentWidget().horizontalScrollBar().isVisible()
