"""Click, count-in, per-loop tolerance and score with real clicks on the whole window (COMP-01, COMP-06 and
COMP-07). The mix player is a double (tests/mix_player_double.py) and the MIDI keyboard is not opened: nothing touches
a sound device."""
from __future__ import annotations

import json

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QMessageBox
from test_stage_e2e import click, make_band_work, open_work, window  # noqa: F401

pytestmark = pytest.mark.usefixtures("process_pool")


def right_click(widget) -> None:
    """Right click as Qt delivers it: a context menu event from the mouse, which the control converts into a
    reset."""
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def set_loop(view, start: float, end: float) -> None:
    """Sets the A-B loop on the controller without mpv (in the tests no file is loaded)."""
    view.controller.loop_start, view.controller.loop_end = start, end
    view.controller.loop_changed.emit(start, end)


def open_practice(qtbot, window, tmp_path):
    make_band_work(tmp_path / "obra")
    open_work(qtbot, window, tmp_path / "obra")
    view = window.work_view
    click(view.sidebar._buttons["practice"])
    assert view.sidebar.current_page() == "practice"
    return view


def test_the_click_strip_turns_on_with_a_click_and_asks_the_mixer_for_the_click(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
    strip = window.work_view.mix.click_strip
    player = window.work_view.mix.player
    click(strip.power_button)
    assert ("set_click_enabled", True) in player.calls
    assert player.click_settings().is_enabled and strip.power_button.isChecked()
    click(strip.power_button)
    assert not player.click_settings().is_enabled


def test_the_strip_volume_asks_for_the_volume_and_right_click_goes_back_to_80(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
    strip = window.work_view.mix.click_strip
    player = window.work_view.mix.player
    strip.volume.slider.setValue(35)
    assert ("set_click_volume", 35) in player.calls
    right_click(strip.volume.slider)
    assert strip.volume.slider.value() == 80
    assert player.click_settings().volume_percent == 80


def test_the_strip_mutes_the_click_with_m(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
    strip = window.work_view.mix.click_strip
    click(strip.mute_button)
    assert ("set_click_muted", True) in window.work_view.mix.player.calls
    right_click(strip.mute_button)
    assert not strip.mute_button.isChecked()


def test_the_strip_stays_off_if_there_is_no_beat(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
    view = window.work_view
    view.mix.player.is_click_possible = False
    view.mix.player.click_changed.emit()
    assert not view.mix.click_strip.power_button.isEnabled()
    assert "tempo" in view.mix.click_strip.toolTip()


def test_the_practice_panel_turns_on_the_click_and_is_saved_in_practice_json(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    panel = view.click_panel
    click(panel.click_check.switch)
    assert view.controller.click_settings().is_enabled
    view.practice_journal.close()
    saved = json.loads((tmp_path / "obra" / "Transcripcion" / "practice.json").read_text(encoding="utf-8"))
    assert saved["settings"]["click"]["is_enabled"] is True


def test_the_count_in_is_chosen_and_right_click_turns_it_off(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    control = view.click_panel.count_in_control
    click(control.button("2"))
    assert view.controller.click_settings().count_in_bars == 2
    right_click(control)
    assert control.current() == "0" and view.controller.click_settings().count_in_bars == 0


def test_the_fixed_tempo_is_asked_for_and_right_click_goes_back_to_auto(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    spin = view.click_panel.bpm_spin
    spin.setValue(90)
    assert view.controller.click_settings().bpm == 90.0
    right_click(spin)
    assert spin.value() == 0 and view.controller.click_settings().bpm is None


def test_the_tolerance_of_a_loop_is_saved_in_the_loop_and_right_click_goes_back_to_30(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    view.markers.add_loop(1.0, 3.0, "Pasaje")
    set_loop(view, 1.0, 3.0)
    spin = view.wait_panel.tolerance_spin
    spin.setValue(80)
    assert view.markers.find_loop(1.0, 3.0).tolerance_ms == 80
    markers = json.loads((tmp_path / "obra" / "Transcripcion" / "markers.json").read_text(encoding="utf-8"))
    assert markers["loops"][0]["tolerance_ms"] == 80
    right_click(spin)
    assert spin.value() == 30
    assert view.markers.find_loop(1.0, 3.0).tolerance_ms is None
    markers = json.loads((tmp_path / "obra" / "Transcripcion" / "markers.json").read_text(encoding="utf-8"))
    assert "tolerance_ms" not in markers["loops"][0]


def test_the_tolerance_without_loop_is_saved_in_the_work(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    view.wait_panel.tolerance_spin.setValue(60)
    assert view.practice_journal.settings().tolerance_ms == 60
    right_click(view.wait_panel.tolerance_spin)
    assert view.wait_panel.tolerance_spin.value() == 30 and view.practice_journal.settings().tolerance_ms is None


def test_the_score_per_chord_and_the_streak_show_in_the_panel(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    session = view.wait_session
    session.set_enabled(True)
    tracker = session.tracker
    tracker.stats.record_chord(1, True)
    tracker.stats.record_chord(1, True)
    tracker.stats.record_chord(1, False)
    tracker.streak, tracker.best_streak = 0, 2
    view.wait_panel.refresh()
    text = view.wait_panel.stats_label.text()
    assert "2 of 3" in text and "67 %" in text and "best 2" in text
    session.set_enabled(False)


def test_the_history_shows_the_time_the_streak_and_deleting_asks_for_confirmation(qtbot, window, tmp_path, monkeypatch):
    from zapada.works.practice_log import PracticeEntry

    view = open_practice(qtbot, window, tmp_path)
    journal = view.practice_journal
    today = journal._today()
    journal.data.entries = [PracticeEntry(today, 600.0, 75, (1.0, 3.0), 10, 2, 8, 10)]
    journal.changed.emit()
    panel = view.click_panel.history_panel
    assert "10 min" in panel.total_label.text() and "streak: 1 days" in panel.total_label.text()
    assert "up to 75 %" in panel.loops_label.text() and "chords 80 %" in panel.loops_label.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    click(panel.clear_button)
    assert journal.data.entries
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    click(panel.clear_button)
    assert not journal.data.entries and "Nothing practiced yet." in panel.loops_label.text()
