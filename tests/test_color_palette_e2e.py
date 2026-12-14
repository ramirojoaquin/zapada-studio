"""Color-blind palette end to end: the main window with a band work open and the Settings dialog
with real clicks and keys. Choosing the palette changes live, without restarting, the color of the multitrack
lanes, of the Tracks panel rows and of the viewers; Cancel reverts it, Save remembers it, right click
goes back to Standard and the command palette action toggles it."""
from __future__ import annotations

from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QDialogButtonBox
from test_curated_tracks_e2e import SECONDS, WORK_ID, controller, lane, window  # noqa: F401
from test_mix_integration_e2e import TONES, open_band_work
from test_mix_ui_e2e import click, right_click

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS_BY_ID
from zapada.app.ui import color_palettes, theme

pytestmark = pytest.mark.usefixtures("english", "process_pool")

STANDARD_BASS = "#52d0b3"
COLORBLIND_BASS = "#009e73"


@pytest.fixture(autouse=True)
def restore_standard_palette():
    """Every test starts and ends on the Standard palette. Restyling the application costs seconds with a window
    open, so it only happens when a test left another palette."""
    if theme.active_palette() != color_palettes.STANDARD:
        theme.apply_palette(color_palettes.STANDARD)
    yield
    if theme.active_palette() != color_palettes.STANDARD:
        theme.apply_palette(color_palettes.STANDARD)
    if theme.is_high_contrast():
        theme.apply_high_contrast(False)


@pytest.fixture
def band_work(window, qtbot, tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True)
    open_band_work(qtbot, window, paths.root)
    return paths.root


def bass_bar_color(window) -> str:
    """The color of the bass lane header bar, as it is painted (style sheet)."""
    return lane(window, "bass").color_bar.styleSheet().split("background: ")[1].split(";")[0]


def open_settings(qtbot, window) -> SettingsDialog:
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def choose_palette(qtbot, dialog: SettingsDialog, name: str) -> None:
    """Clicks the option of the segmented control."""
    click(dialog.palette_choice.button(name))
    qtbot.waitUntil(lambda: dialog.palette_choice.current() == name)


def test_the_settings_combo_changes_the_colors_live_and_cancel_restores_them(qtbot, window, band_work):
    assert bass_bar_color(window) == STANDARD_BASS
    dialog = open_settings(qtbot, window)
    assert dialog.palette_choice.current() == color_palettes.STANDARD
    choose_palette(qtbot, dialog, color_palettes.COLORBLIND)
    assert theme.active_palette() == color_palettes.COLORBLIND
    assert bass_bar_color(window) == COLORBLIND_BASS
    assert window.work_view.multitrack.contents["bass"].color.name() == COLORBLIND_BASS
    cancel = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel)
    click(cancel)
    assert theme.active_palette() == color_palettes.STANDARD
    assert bass_bar_color(window) == STANDARD_BASS
    assert window.settings.color_palette == color_palettes.STANDARD


def test_save_remembers_the_palette_and_right_click_goes_back_to_standard(qtbot, window, band_work, tmp_path):
    dialog = open_settings(qtbot, window)
    choose_palette(qtbot, dialog, color_palettes.COLORBLIND)
    right_click(dialog.palette_choice)
    assert dialog.palette_choice.current() == color_palettes.STANDARD
    assert theme.active_palette() == color_palettes.STANDARD
    assert bass_bar_color(window) == STANDARD_BASS
    choose_palette(qtbot, dialog, color_palettes.COLORBLIND)
    save = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save)
    click(save)
    assert dialog.result() == SettingsDialog.DialogCode.Accepted
    dialog.save()  # what MainWindow.show_settings does when returning from exec()
    assert window.settings.color_palette == color_palettes.COLORBLIND
    reopened = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert reopened.color_palette == color_palettes.COLORBLIND
    assert bass_bar_color(window) == COLORBLIND_BASS


def test_the_command_palette_action_toggles_and_the_viewers_and_the_mixer_follow(qtbot, window, band_work):
    assert "toggle_colorblind_palette" in SHORTCUTS_BY_ID
    work_view = window.work_view
    assert work_view.stage.keyboard.palette().right_hand.name() == theme.RIGHT_HAND.name() == "#fa9b1d"
    action = window.actions_by_id["toggle_colorblind_palette"]
    assert action.isCheckable() and not action.isChecked()
    action.trigger()
    assert theme.active_palette() == color_palettes.COLORBLIND
    assert work_view.stage.keyboard.palette().right_hand.name() == "#e69f00"
    assert work_view.stage.falling.palette().left_hand.name() == "#56b4e9"
    assert work_view.stage.overlay_keyboard.palette().right_hand.name() == "#e69f00"
    assert COLORBLIND_BASS in work_view.multitrack.dock.strips["bass"].color_bar.styleSheet()
    assert window.settings.color_palette == color_palettes.COLORBLIND
    window.sync_checked_actions()
    assert action.isChecked()
    assert bass_bar_color(window) == COLORBLIND_BASS
    action.trigger()
    window.sync_checked_actions()
    assert theme.active_palette() == color_palettes.STANDARD and not action.isChecked()
    assert bass_bar_color(window) == STANDARD_BASS


def test_the_high_contrast_switch_changes_the_interface_live_and_cancel_restores_it(qtbot, window, band_work):
    standard_text = theme.TEXT_FAINT.name()
    dialog = open_settings(qtbot, window)
    assert not dialog.high_contrast_switch.isChecked()
    click(dialog.high_contrast_switch)
    assert dialog.high_contrast_switch.isChecked() and theme.is_high_contrast()
    assert theme.TEXT_FAINT.name() != standard_text
    assert color_palettes.contrast_ratio(theme.TEXT_FAINT.name(), theme.BACKGROUND.name()) >= 7.0
    choose_palette(qtbot, dialog, color_palettes.COLORBLIND)
    assert theme.is_high_contrast() and theme.active_palette() == color_palettes.COLORBLIND
    cancel = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel)
    click(cancel)
    assert not theme.is_high_contrast() and theme.TEXT_FAINT.name() == standard_text
    assert theme.active_palette() == color_palettes.STANDARD
    assert not window.settings.high_contrast


def test_save_remembers_high_contrast_and_the_export_carries_it(qtbot, window, band_work, tmp_path):
    dialog = open_settings(qtbot, window)
    click(dialog.high_contrast_switch)
    choose_palette(qtbot, dialog, color_palettes.COLORBLIND)
    click(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save))
    dialog.save()
    assert window.settings.high_contrast
    reopened = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert reopened.high_contrast
    context = window.work_view._export_context()
    assert context.is_high_contrast and context.palette == color_palettes.COLORBLIND
    assert theme.is_high_contrast()


def test_the_command_palette_action_toggles_high_contrast(qtbot, window, band_work):
    assert "toggle_high_contrast" in SHORTCUTS_BY_ID
    action = window.actions_by_id["toggle_high_contrast"]
    assert action.isCheckable() and not action.isChecked()
    action.trigger()
    window.sync_checked_actions()
    assert theme.is_high_contrast() and window.settings.high_contrast and action.isChecked()
    action.trigger()
    window.sync_checked_actions()
    assert not theme.is_high_contrast() and not window.settings.high_contrast and not action.isChecked()
