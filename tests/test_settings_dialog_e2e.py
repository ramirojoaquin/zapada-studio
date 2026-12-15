"""The Settings dialog with real clicks and keys: every changed control saves its setting, and the dialog adapts to a
narrow screen without clipping any control."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QRect, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QSlider
from ui_clicks import click, right_click

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.ui import color_palettes, theme
from zapada.app.ui.controls import SegmentedControl
from zapada.runtime import device, engine_options, resource_budget, updates
from zapada.works.view_state import DEFAULT_LOOKAHEAD_SECONDS


@pytest.fixture
def settings(tmp_path, monkeypatch) -> AppSettings:
    monkeypatch.delenv(updates.NO_UPDATE_CHECK_ENV, raising=False)
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


@pytest.fixture
def dialog(qtbot, settings, dark_theme) -> SettingsDialog:
    window = SettingsDialog(settings)
    qtbot.addWidget(window)
    window.show()
    yield window
    theme.apply_palette(color_palettes.STANDARD)


def test_each_segmented_choice_saves_the_clicked_option(dialog, settings):
    click(dialog.theme_choice.button(theme.LIGHT))
    click(dialog.palette_choice.button(color_palettes.COLORBLIND))
    click(dialog.check_updates_switch)
    click(dialog.install_updates_switch)
    click(dialog.fullscreen_choice.button("below"))
    click(dialog.device_choice.button(device.CPU))
    click(dialog.quality_choice.button(engine_options.BALANCED))
    click(dialog.parallel_choice.button(resource_budget.MANUAL))
    dialog.save()
    assert settings.theme == theme.LIGHT
    assert settings.color_palette == color_palettes.COLORBLIND
    assert not settings.is_update_check_automatic and settings.is_update_install_automatic
    assert settings.fullscreen_keyboard == "below"
    assert settings.transcription_device == device.CPU
    assert settings.separation_quality == engine_options.BALANCED
    assert settings.parallel_mode == resource_budget.MANUAL


def test_the_lookahead_slider_shows_its_value_and_saves_it(dialog, settings):
    value_label = dialog.lookahead_row.findChild(QLabel)
    assert value_label.text() == f"{DEFAULT_LOOKAHEAD_SECONDS:.1f} s"
    dialog.lookahead_slider.setFocus()
    QTest.keyClick(dialog.lookahead_slider, Qt.Key.Key_Right)
    assert value_label.text() == "4.5 s"
    dialog.save()
    assert settings.default_lookahead == pytest.approx(DEFAULT_LOOKAHEAD_SECONDS + 0.5)
    right_click(dialog.lookahead_slider)
    assert value_label.text() == f"{DEFAULT_LOOKAHEAD_SECONDS:.1f} s"


def test_the_manual_job_sliders_save_and_follow_the_mode(dialog, settings):
    assert not dialog.manual_gpu_row.isEnabled()
    click(dialog.parallel_choice.button(resource_budget.MANUAL))
    assert dialog.manual_gpu_row.isEnabled() and dialog.manual_cpu_row.isEnabled()
    dialog.manual_gpu_slider.setFocus()
    QTest.keyClick(dialog.manual_gpu_slider, Qt.Key.Key_Right)
    dialog.save()
    assert settings.manual_gpu_jobs == resource_budget.DEFAULT_MANUAL_GPU_JOBS + 1
    click(dialog.parallel_choice.button(resource_budget.AUTOMATIC))
    assert not dialog.manual_gpu_row.isEnabled()


def test_cancel_restores_the_theme_and_palette_chosen_with_the_segments(dialog):
    click(dialog.theme_choice.button(theme.LIGHT))
    click(dialog.palette_choice.button(color_palettes.COLORBLIND))
    assert theme.theme_choice() == theme.LIGHT and theme.active_palette() == color_palettes.COLORBLIND
    dialog.reject()
    assert theme.theme_choice() == theme.DARK and theme.active_palette() == color_palettes.STANDARD


def test_high_contrast_switch_saves_and_switches_the_theme_and_cancel_restores_it(qtbot, settings, dark_theme):
    revision = theme.revision()
    try:
        saved = SettingsDialog(settings)
        qtbot.addWidget(saved)
        saved.show()
        assert not theme.is_high_contrast() and not settings.high_contrast
        click(saved.high_contrast_switch)
        assert saved.high_contrast_switch.isChecked() and theme.is_high_contrast()
        assert theme.revision() > revision
        saved.save()
        assert settings.high_contrast is True
        assert theme.is_high_contrast()

        cancelled = SettingsDialog(settings)
        qtbot.addWidget(cancelled)
        cancelled.show()
        click(cancelled.high_contrast_switch)
        assert not theme.is_high_contrast()
        cancelled.reject()
        assert theme.is_high_contrast() and settings.high_contrast is True
    finally:
        theme.apply_high_contrast(False)


def test_every_setting_has_a_help_line(dialog):
    captions = [label for label in dialog.findChildren(QLabel) if label.objectName() == "Caption"]
    assert len([label for label in captions if label.text()]) >= 14


@pytest.mark.parametrize("width", [900, 640])
def test_every_control_fits_inside_the_dialog_at_a_narrow_width(dialog, width):
    dialog.resize(width, 1000)
    QTest.qWait(50)
    viewport = dialog._scroll.viewport()
    assert dialog._scroll.horizontalScrollBar().maximum() == 0
    limit = QRect(0, 0, viewport.width(), 100000)
    controls = (*dialog.findChildren(SegmentedControl), *dialog.findChildren(QSlider),
                *dialog.findChildren(QComboBox), *dialog.findChildren(QAbstractButton))
    controls = [control for control in controls if dialog._scroll.widget().isAncestorOf(control)]
    assert controls
    for control in controls:
        if not control.isVisibleTo(dialog):
            continue
        top_left = control.mapTo(viewport, control.rect().topLeft())
        area = QRect(top_left, control.size())
        assert limit.contains(area), (control, area, limit)


def test_splitting_other_at_import_is_chosen_only_for_the_processor(qtbot, settings, monkeypatch, dark_theme):
    """With a graphics card every import splits "other" (the switch is on and disabled); on the processor it starts on
    demand and a click on the switch makes the imports split it right away."""
    monkeypatch.setattr(device, "has_gpu_driver", lambda version=None: True)
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    window = SettingsDialog(settings)
    qtbot.addWidget(window)
    window.show()
    assert window.others_switch.isChecked() and not window.others_switch.isEnabled()
    click(window.device_choice.button(device.CPU))
    assert window.others_switch.isEnabled() and not window.others_switch.isChecked()
    click(window.others_switch)
    assert window.others_switch.isChecked()
    window.save()
    assert settings.is_others_separation_on_cpu and settings.is_others_separation_at_import
    click(window.others_switch)
    window.save()
    assert settings.is_on_cpu and not settings.is_others_separation_at_import
    click(window.device_choice.button(device.AUTO))
    assert window.others_switch.isChecked() and not window.others_switch.isEnabled()
