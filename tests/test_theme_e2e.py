"""Light theme end to end: Settings with real clicks and keys on the window with a band work open.
Choosing Light and Save changes live, without restarting, the window palette, the background, the chips, the transport,
the
header logo and the viewers; going back to Dark restores them. The command palette action goes through all
three."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage, QPalette
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QWidget
from test_color_palette_e2e import open_settings
from test_curated_tracks_e2e import SECONDS, WORK_ID, window  # noqa: F401
from test_mix_integration_e2e import TONES, open_band_work
from test_mix_ui_e2e import click

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS_BY_ID
from zapada.app.ui import brand, color_palettes, theme
from zapada.app.viewers.drums.drum_viewer import OffscreenDrums
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame

pytestmark = pytest.mark.usefixtures("english", "process_pool")


@pytest.fixture(scope="module", autouse=True)
def end_on_dark_standard(qapp):
    """The module leaves the application on the dark theme and the Standard palette, as the other modules expect."""
    yield
    theme.apply_theme(theme.DARK, qapp)
    theme.apply_palette(color_palettes.STANDARD)


@pytest.fixture(autouse=True)
def follow_system(qapp):
    """Like a fresh install: follows the system (dark without a scheme on the test platform) with its style sheet.
    Restyling the application costs seconds with a window open, so it only happens when the previous test left
    something else; the conftest gives the style sheet back empty after each test, so an empty one counts too."""
    if theme.theme_choice() != theme.SYSTEM or not qapp.styleSheet():
        theme.apply_theme(theme.SYSTEM, qapp)
    if theme.active_palette() != color_palettes.STANDARD:
        theme.apply_palette(color_palettes.STANDARD)


@pytest.fixture
def band_work(window, qtbot, tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True)
    open_band_work(qtbot, window, paths.root)
    return paths.root


def choose_theme(qtbot, dialog: SettingsDialog, name: str) -> None:
    """Clicks the option of the segmented control."""
    click(dialog.theme_choice.button(name))
    qtbot.waitUntil(lambda: dialog.theme_choice.current() == name)


def save_settings(dialog: SettingsDialog) -> None:
    click(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save))
    assert dialog.result() == SettingsDialog.DialogCode.Accepted
    dialog.save()  # what MainWindow.show_settings does when returning from exec()


def mean_lightness(widget: QWidget) -> float:
    """The mean lightness (0 to 255) of the widget as it is painted."""
    QApplication.processEvents()
    image = widget.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
    raw = np.frombuffer(image.constBits(), dtype=np.uint8, count=image.bytesPerLine() * image.height())
    return float(raw.reshape(image.height(), image.bytesPerLine())[:, :image.width() * 3].mean())


def snapshot(window) -> dict:
    work_view = window.work_view
    return {"window": QApplication.instance().palette().color(QPalette.ColorRole.Window).name(),
            "background": mean_lightness(work_view),
            "chip": mean_lightness(work_view.transport.loop_a_button),
            "transport": mean_lightness(work_view.transport),
            "logo": window.header.logo_label.source_path,
            "white_key": work_view.stage.keyboard.palette().white_key.name(),
            "falling": work_view.stage.falling.palette().background.name()}


def test_settings_light_and_save_changes_everything_live_and_dark_restores_it(qtbot, window, band_work, tmp_path):
    dark = snapshot(window)
    assert dark["window"] == "#14100d" and dark["logo"] == brand.WORDMARK_PATH
    dialog = open_settings(qtbot, window)
    assert dialog.theme_choice.current() == theme.SYSTEM
    choose_theme(qtbot, dialog, theme.LIGHT)
    save_settings(dialog)
    assert window.settings.theme == theme.LIGHT
    assert AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)).theme == theme.LIGHT
    light = snapshot(window)
    assert light["window"] == theme.BACKGROUND.name() == "#f9f3ef"
    assert light["background"] > dark["background"] + 100
    assert light["chip"] > dark["chip"] + 60
    assert light["transport"] > dark["transport"] + 100
    assert light["logo"] == brand.WORDMARK_LIGHT_PATH
    assert light["white_key"] == theme.KEY_WHITE.name() != dark["white_key"]
    assert light["falling"] == theme.BACKGROUND.name() != dark["falling"]

    dialog = open_settings(qtbot, window)
    choose_theme(qtbot, dialog, theme.DARK)
    save_settings(dialog)
    assert window.settings.theme == theme.DARK
    back = snapshot(window)
    assert (back["window"], back["logo"]) == (dark["window"], dark["logo"])
    assert (back["white_key"], back["falling"]) == (dark["white_key"], dark["falling"])
    for name in ("background", "chip", "transport"):
        assert abs(back[name] - dark[name]) < 4, name


def test_cancel_restores_the_previous_theme(qtbot, window, band_work):
    dialog = open_settings(qtbot, window)
    choose_theme(qtbot, dialog, theme.LIGHT)
    assert theme.is_light()
    click(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel))
    assert not theme.is_light() and theme.theme_choice() == theme.SYSTEM
    assert window.settings.theme == theme.SYSTEM


def test_cancel_leaves_the_style_sheet_and_the_chips_as_they_were(qtbot, window, band_work, qapp):
    before_sheet, before = qapp.styleSheet(), snapshot(window)
    dialog = open_settings(qtbot, window)
    choose_theme(qtbot, dialog, theme.LIGHT)
    assert qapp.styleSheet() != before_sheet
    click(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel))
    after = snapshot(window)
    assert qapp.styleSheet() == before_sheet
    assert after["chip"] == before["chip"] and after["transport"] == before["transport"]
    for name in ("window", "logo", "white_key"):
        assert after[name] == before[name]
    assert abs(after["background"] - before["background"]) < 4


def test_the_own_viewers_repaint_without_restarting(qapp):
    """A viewer already drawn (with its drum kit cached) takes the new colors on the next frame."""
    scene = OffscreenDrums()
    scene.set_note_color(theme.ACCENT)
    scene.place_offscreen(640, 240, 1.0, 1.0)
    dark = render_frame(QuadFrame(scene), 640, 240, 1.0)
    theme.apply_theme(theme.LIGHT, qapp)
    assert render_frame(QuadFrame(scene), 640, 240, 1.0) != dark
    theme.apply_theme(theme.DARK, qapp)
    assert render_frame(QuadFrame(scene), 640, 240, 1.0) == dark


def test_the_command_palette_action_cycles_through_the_three_themes(qtbot, window, band_work):
    assert "cycle_theme" in SHORTCUTS_BY_ID and not SHORTCUTS_BY_ID["cycle_theme"].keys
    action = window.actions_by_id["cycle_theme"]
    seen = []
    for _ in range(3):
        action.trigger()
        seen.append((window.settings.theme, theme.theme_choice()))
    assert seen == [(theme.DARK, theme.DARK), (theme.LIGHT, theme.LIGHT), (theme.SYSTEM, theme.SYSTEM)]
    assert not theme.is_light()
