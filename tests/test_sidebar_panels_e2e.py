"""Sidebar (Practice, Work and Annotations) with real clicks on a 1500x900 window: the practice ordered by frequency,
the metronome and the wait mode in sight without scrolling, a single switch style, empty labels hidden, the HARMONY
section and the exports together, and the blocks with their fix."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QWidget
from test_practice_e2e import right_click
from test_stage_e2e import click, make_band_work, open_work, window  # noqa: F401

from zapada.app.dialogs.settings_dialog import SettingsDialog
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
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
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


def test_the_metronome_and_the_wait_mode_show_without_scrolling_at_900_px(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    scroll = view.practice_panel.scroll
    for widget in (view.click_panel.click_check.switch, view.practice_panel.toggle_button,
                   view.wait_panel.toggle_button):
        assert widget.isVisible()
        assert is_inside_window(window, widget), widget
        assert widget.mapTo(scroll.viewport(), QPoint(0, 0)).y() + widget.height() <= scroll.viewport().height()
    assert scroll.verticalScrollBar().value() == 0


def test_the_practice_is_ordered_by_frequency(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    order = [view.click_panel, view.practice_panel.progressive, view.wait_panel, view.wait_panel.lights_panel,
             view.click_panel.history_panel]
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
    assert not view.controller.can_click() and not view.controller.is_mix_loaded()
    assert panel.status_label.isVisible() and "separated tracks" in panel.status_label.text()
    assert panel.separate_button.isVisible()
    panel.separate_requested.disconnect()
    with qtbot.waitSignal(panel.separate_requested):
        click(panel.separate_button)


def test_without_a_midi_output_the_button_opens_the_settings(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    lights = view.wait_panel.lights_panel
    view.midi.configure("", "")
    view.wait_session.state_changed.emit()
    assert lights.output_button.isVisible()
    seen_settings: list[SettingsDialog] = []
    click_finished: list[bool] = []

    # The click opens SettingsDialog with exec(), which blocks until it closes: a timer looks for the modal dialog,
    # records it and closes it. If it is not open yet, it retries until the click ends.
    def close_settings_when_open() -> None:
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, SettingsDialog):
            seen_settings.append(dialog)
            dialog.reject()
        elif not click_finished:
            QTimer.singleShot(20, close_settings_when_open)

    QTimer.singleShot(0, close_settings_when_open)
    with qtbot.waitSignal(view.settings_requested):
        click(lights.output_button)
    click_finished.append(True)
    assert len(seen_settings) == 1


def test_the_lights_switch_turns_them_on_and_right_click_turns_them_off(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    lights = view.wait_panel.lights_panel
    click(lights.switch_row.switch)
    assert view.wait_session.is_lighting and lights.status_label.isVisible()
    right_click(lights.switch_row.switch)
    assert not view.wait_session.is_lighting and not lights.status_label.isVisible()


def test_no_empty_label_leaves_a_gap(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    labels = [view.wait_panel.stats_label, view.wait_panel.summary_label, view.wait_panel.error_label,
              view.wait_panel.lights_panel.status_label, view.click_panel.status_label]
    for label in labels:
        assert label.text() or not label.isVisible(), label
    assert not view.wait_panel.reset_button.isVisible()
    click(view.wait_panel.toggle_button)
    assert view.wait_panel.reset_button.isVisible()
    for label in labels:
        assert label.text() or not label.isVisible(), label
    click(view.wait_panel.toggle_button)
    assert not view.wait_panel.reset_button.isVisible()


def test_the_history_is_cleared_with_the_title_icon(qtbot, window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    view = open_page(qtbot, window, tmp_path, "practice")
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *_args: asked.append(1) or QMessageBox.StandardButton.No)
    history = view.click_panel.history_panel
    click(history.clear_button)
    assert asked == [1] and history.clear_button.isVisible()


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
             panel.export_musicxml_button, panel.export_daw_button, panel.export_package_button]
    cells = [panel.export_grid.getItemPosition(panel.export_grid.indexOf(widget))[:2] for widget in order]
    assert cells == [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1)]
    layout = panel.layout()
    assert layout.indexOf(panel.export_grid) + 1 == layout.indexOf(panel.include_audio_check)
    assert isinstance(panel.include_audio_check, SwitchRow) and panel.is_audio_included()
    assert layout.indexOf(panel.clean_audio_button) > layout.indexOf(panel.include_audio_check)
    assert panel.include_audio_check.label.text() == "Include the audio"
    assert layout.indexOf(panel.include_audio_check) + 1 == layout.indexOf(panel.include_takes_check)
    assert not panel.are_takes_included()


def test_the_takes_switch_adds_the_takes_to_the_exported_package_only_when_on(qtbot, window, tmp_path, monkeypatch):
    view = open_page(qtbot, window, tmp_path, "work")
    panel = view.actions_panel
    target = tmp_path / "out" / "work.zapada"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *args, **kwargs: (str(target), "")))
    queued = []
    monkeypatch.setattr(view.queue, "enqueue", lambda label, arguments, *args, **kwargs: queued.append(arguments))

    click(panel.export_package_button)
    click(panel.include_takes_check.switch)
    assert panel.are_takes_included()
    click(panel.export_package_button)

    assert [arguments[0] for arguments in queued] == ["export-work", "export-work"]
    assert "--include-takes" not in queued[0] and "--include-takes" in queued[1]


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
