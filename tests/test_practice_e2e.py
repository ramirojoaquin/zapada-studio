"""Click and count-in with real clicks on the whole window.
The mix player is a double (tests/mix_player_double.py):
nothing touches a sound device."""
from __future__ import annotations

import json

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication
from test_stage_e2e import click, make_band_work, open_work, window  # noqa: F401

from zapada.audio.click import ClickSettings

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
    make_band_work(tmp_path / "work")
    open_work(qtbot, window, tmp_path / "work")
    view = window.work_view
    click(view.sidebar._buttons["practice"])
    assert view.sidebar.current_page() == "practice"
    return view


def test_the_click_strip_turns_on_with_a_click_and_asks_the_mixer_for_the_click(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "work"))
    strip = window.work_view.mix.click_strip
    player = window.work_view.mix.player
    click(strip.power_button)
    assert ("set_click_enabled", True) in player.calls
    assert player.click_settings().is_enabled and strip.power_button.isChecked()
    click(strip.power_button)
    assert not player.click_settings().is_enabled


def test_the_strip_volume_asks_for_the_volume_and_right_click_goes_back_to_80(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "work"))
    strip = window.work_view.mix.click_strip
    player = window.work_view.mix.player
    strip.volume.slider.setValue(35)
    assert ("set_click_volume", 35) in player.calls
    right_click(strip.volume.slider)
    assert strip.volume.slider.value() == 80
    assert player.click_settings().volume_percent == 80


def test_the_strip_mutes_the_click_with_m(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "work"))
    strip = window.work_view.mix.click_strip
    click(strip.mute_button)
    assert ("set_click_muted", True) in window.work_view.mix.player.calls
    right_click(strip.mute_button)
    assert not strip.mute_button.isChecked()


def test_the_strip_stays_off_if_there_is_no_beat(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "work"))
    view = window.work_view
    view.mix.player.is_click_possible = False
    view.mix.player.click_changed.emit()
    assert not view.mix.click_strip.power_button.isEnabled()
    assert "tempo" in view.mix.click_strip.toolTip()


def test_the_practice_panel_turns_on_the_click(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    panel = view.click_panel
    click(panel.click_check.switch)
    assert view.controller.click_settings().is_enabled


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


def test_the_click_and_the_count_in_are_kept_per_work_in_view_json(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    click(view.click_panel.click_check.switch)
    click(view.click_panel.count_in_control.button("2"))
    view.click_panel.bpm_spin.setValue(90)
    saved = json.loads((tmp_path / "work" / "Transcription" / "view.json").read_text(encoding="utf-8"))["click"]
    assert saved["enabled"] is True and saved["count_in"] == 2 and saved["bpm"] == 90.0
    window.work_view.close_work()
    window.work_view.controller.set_click_settings(ClickSettings())
    open_work(qtbot, window, tmp_path / "work")
    settings = window.work_view.controller.click_settings()
    assert (settings.is_enabled, settings.count_in_bars, settings.bpm) == (True, 2, 90.0)
    assert window.work_view.click_panel.click_check.switch.isChecked()
