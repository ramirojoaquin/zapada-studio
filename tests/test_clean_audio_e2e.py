"""Clean audio with real clicks on the whole window (COMP-21): the Work panel button, Ctrl+Shift+L and the palette
open the dialog; what to clean is chosen, the clean-audio job really runs, A (original) is compared with B (clean) and
the cleaning is discarded. The original is not touched. Right click goes back to the default."""
from __future__ import annotations

import numpy as np
import pytest
import soundfile
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox
from test_curation_palette_e2e import run_from_palette
from test_mix_ui_e2e import click, right_click
from test_multitrack_e2e import band_work, english, open_band_work, window  # noqa: F401

from zapada.app.tasks.jobs import JobStatus
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

CONTROL_SHIFT = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
RATE = 22050


@pytest.fixture(autouse=True)
def confirm_quit_with_jobs(monkeypatch):
    """If a job is still running when the window closes (for example, after a failed assertion), closing asks with
    a modal box and the test would never finish: it answers yes, as the person would, and the queue cancels the
    job."""
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments, **keywords: QMessageBox.StandardButton.Yes)


def tick(check) -> None:
    """Click on the check box (a QCheckBox only responds over its box and its text, not over the rest of the
    row)."""
    click(check, QPoint(6, check.height() // 2))


def write_dirty_audio(root) -> None:
    """An audio with 50 Hz hum, background noise and clicks: what the cleaning has to fix."""
    times = np.arange(RATE * 8) / RATE
    music = 0.25 * np.sin(2 * np.pi * 440 * times) * np.abs(np.sin(2 * np.pi * 0.7 * times))
    hum = 0.08 * np.sin(2 * np.pi * 50 * times) + 0.04 * np.sin(2 * np.pi * 100 * times)
    noise = np.random.default_rng(3).normal(0.0, 0.005, len(times))
    audio = music + hum + noise
    for position in (RATE, RATE * 3, RATE * 5):
        audio[position] += 0.8
    soundfile.write(str(WorkPaths(root).audio_file), np.stack([audio, audio], axis=1), RATE, subtype="PCM_16")


def open_dialog_from_work_panel(qtbot, window):
    view = window.work_view
    view.sidebar.show_page("work")
    click(view.actions_panel.clean_audio_button)
    qtbot.waitUntil(lambda: view.clean_audio_dialog is not None and view.clean_audio_dialog.isVisible())
    return view.clean_audio_dialog


def test_the_dialog_starts_with_everything_on_and_nothing_to_compare(qtbot, window, band_work):
    write_dirty_audio(band_work)
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert all(check.isChecked() for check in dialog.checks) and dialog.clean_button.isEnabled()
    assert dialog.clean_button.text() == "Clean" and dialog.status_label.text() == "Not cleaned yet"
    assert not dialog.ab.isEnabled() and not dialog.listen_button.isEnabled() and not dialog.discard_button.isEnabled()
    assert not dialog.report_label.isVisible()


def test_nothing_chosen_blocks_cleaning_and_right_click_turns_each_option_back_on(qtbot, window, band_work):
    write_dirty_audio(band_work)
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    for check in dialog.checks:
        tick(check)
    assert not dialog.clean_button.isEnabled() and dialog.status_label.text() == "Choose what to clean"
    for check in dialog.checks:
        right_click(check)
    assert all(check.isChecked() for check in dialog.checks) and dialog.clean_button.isEnabled()


def test_a_work_without_original_audio_cannot_be_cleaned(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    paths = WorkPaths(band_work)
    paths.audio_file.unlink(missing_ok=True)
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert not dialog.clean_button.isEnabled()
    assert dialog.status_label.text() == "This work has no original audio to clean"


def test_clean_listen_compare_and_discard(qtbot, window, band_work):
    write_dirty_audio(band_work)
    paths = WorkPaths(band_work)
    original = paths.audio_file.read_bytes()
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    click(dialog.clean_button)
    job = window.queue.last_job(paths.root, "clean-audio")
    assert job is not None and job.label.startswith("Clean the audio: ")
    assert dialog.status_label.text().startswith("Cleaning the audio") and not dialog.clean_button.isEnabled()
    qtbot.waitUntil(lambda: job.status in (JobStatus.DONE, JobStatus.FAILED), timeout=180000)
    assert job.status == JobStatus.DONE, job.log[-2000:]
    qtbot.waitUntil(lambda: dialog.ab.isEnabled())
    assert paths.audio_file.read_bytes() == original
    assert paths.clean_audio_file.is_file() and paths.clean_audio_report_file.is_file()
    assert dialog.clean_button.text() == "Clean again" and dialog.clean_button.isEnabled()
    assert dialog.report_label.isVisible() and "Hum of 50 Hz" in dialog.report_label.text()
    assert "Clicks repaired" in dialog.report_label.text()
    assert dialog.ab.current() == "original" and dialog.discard_button.isEnabled()
    click(dialog.listen_button)
    assert dialog.preview.is_playing and dialog.listen_button.text() == "Stop"
    assert dialog.side_file() == paths.audio_file
    click(dialog.ab.button("clean"))
    assert dialog.preview.is_playing and dialog.side_file() == paths.clean_audio_file
    click(dialog.listen_button)
    assert not dialog.preview.is_playing and dialog.listen_button.text() == "Listen 10 s"
    right_click(dialog.ab)
    assert dialog.ab.current() == "original"
    click(dialog.discard_button)
    assert not paths.clean_audio_file.exists() and not paths.clean_audio_report_file.exists()
    assert paths.audio_file.read_bytes() == original
    assert not dialog.ab.isEnabled() and dialog.status_label.text() == "Not cleaned yet"
    assert dialog.clean_button.text() == "Clean"


def test_closing_the_dialog_stops_the_listening(qtbot, window, band_work):
    write_dirty_audio(band_work)
    paths = WorkPaths(band_work)
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    click(dialog.clean_button)
    job = window.queue.last_job(paths.root, "clean-audio")
    qtbot.waitUntil(lambda: job.status in (JobStatus.DONE, JobStatus.FAILED), timeout=180000)
    assert job.status == JobStatus.DONE, job.log[-2000:]
    qtbot.waitUntil(lambda: dialog.listen_button.isEnabled())
    click(dialog.listen_button)
    assert dialog.preview.is_playing
    click(dialog.close_button)
    qtbot.waitUntil(lambda: not dialog.isVisible())
    assert not dialog.preview.is_playing


def test_ctrl_shift_l_opens_the_dialog(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    QTest.keyClick(window, Qt.Key.Key_L, CONTROL_SHIFT)
    qtbot.waitUntil(lambda: view.clean_audio_dialog is not None and view.clean_audio_dialog.isVisible())


def test_the_command_palette_opens_the_dialog(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    run_from_palette(window, "clean audio", "Clean the audio")
    qtbot.waitUntil(lambda: view.clean_audio_dialog is not None and view.clean_audio_dialog.isVisible())
