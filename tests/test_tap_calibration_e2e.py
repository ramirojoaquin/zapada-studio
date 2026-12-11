"""Calibrate the input latency by hand with real clicks on the whole window (COMP-06): a fake regular click,
taps with the button, the space bar and the fake microphone, the value that remains in Settings, the right click that
resets it and the command palette. No test opens a real speaker or microphone."""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_curation_palette_e2e import run_from_palette
from test_tap_calibration import FakeOutput
from test_tuning_e2e import backend, click, english, right_click, window  # noqa: F401

from zapada.app.dialogs import settings_dialog as settings_dialog_module
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.dialogs.tap_calibration_dialog import SOURCE_KEYBOARD, SOURCE_MICROPHONE, TapCalibrationDialog
from zapada.audio.tap_calibration import CLICK_COUNT

pytestmark = pytest.mark.usefixtures("process_pool")

LATENCY_MS = 62.0
JITTER_MS = [31.0, -22.0, 3.0, -2.0, 1.0, 0.0, -3.0, 2.0, -1.0, 0.0, 70.0, 2.0, -1.0, 1.0]


class TapRig:
    """The fake clock and speaker of the calibration: the click goes out at once and the clock is moved by the test."""

    def __init__(self) -> None:
        self.now = 0.0
        self.dialogs: list[TapCalibrationDialog] = []

    def clock(self) -> float:
        return self.now

    def output(self, render, sample_rate, block_frames) -> FakeOutput:
        return FakeOutput(render, sample_rate, block_frames, lambda: self.dialogs[-1]._metronome.is_finished)

    def build(self, *args, **kwargs) -> TapCalibrationDialog:
        dialog = TapCalibrationDialog(*args, output_factory=self.output, clock=self.clock, **kwargs)
        self.dialogs.append(dialog)
        return dialog


@pytest.fixture
def rig(monkeypatch) -> TapRig:
    rig = TapRig()
    monkeypatch.setattr(settings_dialog_module, "TapCalibrationDialog", rig.build)
    return rig


def run_in_modal(action) -> None:
    """Runs `action` with the modal dialog that is open, as soon as the event loop shows it."""
    QTimer.singleShot(50, action)


def test_tapping_with_the_button_and_the_space_bar_sets_the_latency_in_settings(qtbot, window, rig):
    dialog_settings = SettingsDialog(window.settings, window, window.audio_input, window.work_view.midi)
    qtbot.addWidget(dialog_settings)
    dialog_settings.show()
    assert dialog_settings.latency_label.text() == "Not calibrated"

    def tap_along() -> None:
        dialog = rig.dialogs[-1]
        assert dialog.isVisible() and not dialog.use_button.isEnabled()
        click(dialog.start_button)
        assert dialog.is_running and not dialog.start_button.isEnabled() and dialog.tap_button.isEnabled()
        for index, (click_time, jitter) in enumerate(zip(dialog._metronome.click_times, JITTER_MS, strict=True)):
            rig.now = click_time + (LATENCY_MS + jitter) / 1000.0
            if index % 2:
                QTest.keyClick(dialog, Qt.Key.Key_Space)
            else:
                click(dialog.tap_button)
        assert dialog.progress_label.text() == f"Taps: {CLICK_COUNT} of {CLICK_COUNT}"
        qtbot.waitUntil(lambda: dialog.use_button.isEnabled(), timeout=5000)
        assert dialog.result_label.text().startswith("Input latency: 6")
        click(dialog.use_button)

    run_in_modal(tap_along)
    click(dialog_settings.tap_calibrate_button)
    assert dialog_settings.input_latency_ms == pytest.approx(LATENCY_MS, abs=2.0)
    assert dialog_settings.latency_label.text() == f"{dialog_settings.input_latency_ms:.1f} ms"
    dialog_settings.save()
    assert window.settings.input_latency_ms == pytest.approx(LATENCY_MS, abs=2.0)
    right_click(dialog_settings.latency_row)
    assert dialog_settings.latency_label.text() == "Not calibrated"


def test_tapping_too_few_times_shows_the_error_and_keeps_the_old_latency(qtbot, window, rig):
    dialog_settings = SettingsDialog(window.settings, window, window.audio_input, window.work_view.midi)
    dialog_settings.input_latency_ms = 41.0
    qtbot.addWidget(dialog_settings)
    dialog_settings.show()

    def tap_few() -> None:
        dialog = rig.dialogs[-1]
        click(dialog.start_button)
        for click_time in dialog._metronome.click_times[:3]:
            rig.now = click_time + 0.06
            click(dialog.tap_button)
        qtbot.waitUntil(lambda: dialog.start_button.isEnabled(), timeout=5000)
        assert "Too few regular taps" in dialog.result_label.text() and not dialog.use_button.isEnabled()
        click(dialog.start_button)
        click(dialog.tap_button)
        right_click(dialog.result_label)
        assert dialog.result_label.text() == "Not measured" and dialog.latency_ms is None
        dialog.reject()

    run_in_modal(tap_few)
    click(dialog_settings.tap_calibrate_button)
    assert dialog_settings.input_latency_ms == 41.0


def test_microphone_hits_count_as_taps(qtbot, window, backend, rig):
    dialog_settings = SettingsDialog(window.settings, window, window.audio_input, window.work_view.midi)
    qtbot.addWidget(dialog_settings)
    dialog_settings.show()

    def hit_along() -> None:
        dialog = rig.dialogs[-1]
        dialog.source_combo.setCurrentIndex(dialog.source_combo.findData(SOURCE_MICROPHONE))
        click(dialog.start_button)
        assert backend.running_streams == 1
        block = 1024
        for click_time, jitter in zip(dialog._metronome.click_times, JITTER_MS, strict=True):
            rig.now = click_time + (LATENCY_MS + jitter) / 1000.0 + block / 48_000
            samples = np.zeros(block, dtype=np.float32)
            samples[0] = 0.6
            backend.active_stream.push(samples)
        qtbot.waitUntil(lambda: dialog.use_button.isEnabled(), timeout=5000)
        click(dialog.use_button)

    run_in_modal(hit_along)
    click(dialog_settings.tap_calibrate_button)
    assert dialog_settings.input_latency_ms == pytest.approx(LATENCY_MS, abs=2.0)
    assert backend.running_streams == 0


def test_the_palette_opens_the_tap_calibration(qtbot, window, rig):
    opened: list[str] = []
    sources: list[object] = []

    def close_modal() -> None:
        modal = QApplication.activeModalWidget()
        if modal is not None:
            opened.append(type(modal).__name__)
            if isinstance(modal, TapCalibrationDialog):
                sources.append(modal.source_combo.currentData())
            modal.reject()
        if "SettingsDialog" not in opened:
            QTimer.singleShot(50, close_modal)

    QTimer.singleShot(50, close_modal)
    shown = run_from_palette(window, "tapping", "Calibrate the input latency by tapping")
    assert "Calibrate the input latency by tapping" in shown
    qtbot.waitUntil(lambda: opened == ["TapCalibrationDialog", "SettingsDialog"], timeout=5000)
    assert sources == [SOURCE_KEYBOARD]
