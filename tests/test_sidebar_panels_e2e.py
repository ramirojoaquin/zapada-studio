"""Sidebar (Practice, Work and Annotations) with real clicks on a 1500x900 window: the practice ordered by frequency,
the metronome and the progressive practice in sight without scrolling, a single switch style, empty labels hidden, the
HARMONY section and the exports together, and the blocks with their fix."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QLabel, QWidget
from test_practice_e2e import right_click
from test_stage_e2e import click, make_band_work, open_work, window  # noqa: F401

from zapada.app.ui.controls import ToggleSwitch
from zapada.app.ui.panel_widgets import SwitchRow
from zapada.app.work.annotations_panel import AnnotationDialog, AnnotationsPanel
from zapada.app.work.lyrics_source import LyricsSourceSection
from zapada.lyrics.sources import SOURCE_LRCLIB, SOURCE_WHISPER
from zapada.works.annotations import Annotation

pytestmark = pytest.mark.usefixtures("process_pool")

WINDOW_WIDTH, WINDOW_HEIGHT = 1500, 900


def open_page(qtbot, window, tmp_path, page: str):
    window.resize(WINDOW_WIDTH, WINDOW_HEIGHT)
    open_work(qtbot, window, make_band_work(tmp_path / "work"))
    view = window.work_view
    click(view.sidebar._buttons[page])
    assert view.sidebar.current_page() == page
    QApplication.processEvents()
    return view


def is_inside_window(window, widget: QWidget) -> bool:
    """The widget fits whole in the window and in the visible part of its scroll area."""
    top = widget.mapTo(window, QPoint(0, 0)).y()
    return top >= 0 and top + widget.height() <= window.height()


def section_top(window, widget: QWidget) -> int:
    return widget.mapTo(window, QPoint(0, 0)).y()


def test_the_metronome_and_the_progressive_practice_show_without_scrolling_at_900_px(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    scroll = view.practice_panel.scroll
    for widget in (view.click_panel.click_check.switch, view.practice_panel.toggle_button):
        assert widget.isVisible()
        assert is_inside_window(window, widget), widget
        assert widget.mapTo(scroll.viewport(), QPoint(0, 0)).y() + widget.height() <= scroll.viewport().height()
    assert scroll.verticalScrollBar().value() == 0


def test_the_practice_is_ordered_by_frequency(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    order = [view.click_panel, view.practice_panel.progressive]
    tops = [section_top(window, widget) for widget in order]
    assert tops == sorted(tops) and len(set(tops)) == len(tops)


def test_the_switch_turns_the_click_on_and_so_does_its_label(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    row = view.click_panel.click_check
    assert isinstance(row.switch, ToggleSwitch) and not view.controller.click_settings().is_enabled
    click(row.switch)
    assert view.controller.click_settings().is_enabled and row.isChecked()
    click(row.label)
    assert not view.controller.click_settings().is_enabled and not row.isChecked()


def test_the_count_in_is_chosen_with_a_click_and_right_click_turns_it_off(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    control = view.click_panel.count_in_control
    click(control.button("2"))
    assert view.controller.click_settings().count_in_bars == 2
    click(control.button("1"))
    assert view.controller.click_settings().count_in_bars == 1
    right_click(control)
    assert control.current() == "0" and view.controller.click_settings().count_in_bars == 0


def test_without_tracks_the_metronome_says_why_and_brings_the_fix(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    panel = view.click_panel
    assert not view.controller.can_click() and not view.controller.are_tracks_loaded()
    assert panel.status_label.isVisible() and "separated tracks" in panel.status_label.text()
    assert panel.separate_button.isVisible()
    panel.separate_requested.disconnect()
    with qtbot.waitSignal(panel.separate_requested):
        click(panel.separate_button)


def test_no_empty_label_leaves_a_gap(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    assert view.click_panel.status_label.text() or not view.click_panel.status_label.isVisible()


def test_in_work_the_three_harmony_buttons_ask_for_what_they_say(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "work")
    panel = view.actions_panel
    requested = []
    view.task_requested.disconnect()
    view.task_requested.connect(requested.append)
    for button, signal in ((panel.analyze_chords_button, panel.analyze_chords_requested),
                           (panel.find_sections_button, panel.find_sections_requested)):
        with qtbot.waitSignal(signal):
            click(button)
    assert len(requested) == 2
    with qtbot.waitSignal(panel.chord_sheet_requested):
        click(panel.chord_sheet_button)
    assert view.chord_sheet_dialog is not None and view.chord_sheet_dialog.isVisible()
    view.close_chord_sheet()


def test_with_chords_the_button_offers_to_read_them_again(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "work")
    panel = view.actions_panel
    assert panel.analyze_chords_button.text() == "Read the chords from the audio"
    panel.set_has_chords(True)
    assert panel.analyze_chords_button.text() == "Read the chords again"


def test_the_exports_go_in_two_columns_and_the_switch_below_the_package(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "work")
    panel = view.actions_panel
    order = [panel.export_video_button, panel.export_audio_button, panel.export_midi_button,
             panel.export_musicxml_button, panel.export_package_button]
    cells = [panel.export_grid.getItemPosition(panel.export_grid.indexOf(widget))[:2] for widget in order]
    assert cells == [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0)]
    layout = panel.layout()
    assert layout.indexOf(panel.export_grid) + 1 == layout.indexOf(panel.include_audio_check)
    assert isinstance(panel.include_audio_check, SwitchRow) and panel.is_audio_included()
    assert panel.include_audio_check.label.text() == "Include the audio"


def test_the_other_source_menu_lists_the_sources_and_disables_whisper_with_its_reason(qtbot):
    section = LyricsSourceSection()
    qtbot.addWidget(section)
    section.show()
    section.show_source(SOURCE_WHISPER, False, True)
    click(section.more_button)
    qtbot.waitUntil(section.menu.isVisible)
    assert [action.text() for action in section.menu.actions() if action.text()] == [
        "Search lyrics on LRCLIB...", "Paste lyrics...", "Open .lrc file...", "Back to Whisper lyrics"]
    assert not section.whisper_action.isEnabled() and "already" in section.whisper_action.toolTip()
    section.menu.hide()


def test_back_to_whisper_is_disabled_with_a_reason_if_it_is_already_the_lyrics_or_there_are_none(qtbot):
    section = LyricsSourceSection()
    qtbot.addWidget(section)
    section.show_source(SOURCE_WHISPER, False, True)
    assert not section.whisper_action.isEnabled() and "already" in section.whisper_action.toolTip()
    section.show_source(None, False, False)
    assert not section.whisper_action.isEnabled() and "no lyrics" in section.whisper_action.toolTip()
    assert not section.edit_button.isEnabled() and "first" in section.edit_button.toolTip()
    section.show_source(SOURCE_LRCLIB, False, True)
    assert section.whisper_action.isEnabled() and section.edit_button.isEnabled()
    assert section.menu.toolTipsVisible()


def test_the_annotation_box_has_its_title_and_add_says_its_shortcut(qtbot):
    dialog = AnnotationDialog(Annotation("", 12.0, 12.0, ""), [], "")
    qtbot.addWidget(dialog)
    headings = [label.text() for label in dialog.findChildren(QLabel) if label.objectName() == "SectionTitle"]
    assert headings and headings[0].startswith("Annotation at ")
    panel = AnnotationsPanel()
    qtbot.addWidget(panel)
    assert panel.add_button.toolTip().startswith("Note at the current position")
