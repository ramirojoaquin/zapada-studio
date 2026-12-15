"""Export audio with real clicks on the whole window: the Work panel button, Ctrl+Shift+E and the palette
open the dialog; the mix and/or tracks, the format, the range, the folder and the name are chosen; cancelling queues
nothing;
on accept the export-audio job really runs and writes the files. Right click goes back to the default."""
from __future__ import annotations

from pathlib import Path

import pytest
import soundfile
from mix_work import write_tone
from PySide6.QtCore import QPoint, QStandardPaths, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox
from test_curation_palette_e2e import run_from_palette
from test_export_dialog_e2e import replace_text
from test_mix_ui_e2e import click, right_click
from test_multitrack_e2e import band_work, english, open_band_work, window  # noqa: F401

from zapada.app.dialogs.audio_export_dialog import default_name
from zapada.app.dialogs.export_common import music_folder
from zapada.app.tasks.jobs import JobStatus
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

CONTROL_SHIFT = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier


@pytest.fixture(autouse=True)
def confirm_quit_with_jobs(monkeypatch):
    """If a job is still running when the window closes (for example, after a failed assertion), closing asks with
    a modal box and the test would never finish: it answers yes, as the person would, and the queue cancels the
    job."""
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments, **keywords: QMessageBox.StandardButton.Yes)


@pytest.fixture(autouse=True)
def music_folder_of_the_user(tmp_path, monkeypatch):
    """A Music folder that is not the home folder, whatever the machine running the test configures."""
    monkeypatch.setattr(QStandardPaths, "standardLocations", staticmethod(lambda location: [str(tmp_path / "Music")]))


def tick(check) -> None:
    """Click on the check box (a QCheckBox only responds over its box and its text, not over the rest of the
    row)."""
    click(check, QPoint(6, check.height() // 2))


def write_original_audio(root) -> None:
    """The current mix is the original: the work needs its original audio (Transcription/audio.wav)."""
    write_tone(WorkPaths(root).audio_file, 330.0, 20.0)


def open_dialog_from_work_panel(qtbot, window):
    view = window.work_view
    view.sidebar.show_page("export")
    click(view.export_panel.export_audio_button)
    qtbot.waitUntil(lambda: view.audio_export_dialog is not None and view.audio_export_dialog.isVisible())
    return view.audio_export_dialog


def test_the_dialog_starts_with_the_mix_in_wav_and_the_tracks_of_the_work(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert dialog.mix_check.isChecked() and dialog.format.current() == "wav" and dialog.range.current() == "whole"
    assert set(dialog.track_checks) >= {"piano", "bass"} and not dialog.selected_tracks()
    assert not dialog.range.button("loop").isEnabled()
    assert dialog.folder_edit.text() == str(music_folder()) and dialog.name_edit.text()
    assert "100% speed" in dialog.mix_label.text() and dialog.export_button.isEnabled()


def test_the_tracks_are_a_tree_of_families_each_listed_once(qtbot, window, band_work):
    """Vocals and Drums show closed, once each; their caret opens the children. The family exports its whole track
    and a child only itself, with the name the dialog shows in the file name."""
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    shown = [track for track, check in dialog.track_checks.items() if check.isVisibleTo(dialog)]
    assert shown == ["vocals", "drums", "bass", "guitar", "piano", "other"]
    names = [dialog.track_checks[track].text() for track in shown]
    assert names == ["Vocals", "Drums", "Bass", "Guitar", "Piano", "Unidentified instruments"]
    click(dialog.track_carets["vocals"])
    assert dialog.track_checks["lead_vocals"].isVisibleTo(dialog)
    assert dialog.track_checks["backing_vocals"].text() == "Backing vocals"
    assert not dialog.track_checks["kick"].isVisibleTo(dialog)
    tick(dialog.track_checks["lead_vocals"])
    click(dialog.track_carets["drums"])
    tick(dialog.track_checks["drums"])
    tick(dialog.track_checks["snare"])
    request = dialog.request()
    assert request.tracks == ("lead_vocals", "drums", "snare")
    assert request.track_names == {"lead_vocals": "Lead vocals", "drums": "Drums", "snare": "Snare"}
    click(dialog.track_carets["vocals"])
    assert not dialog.track_checks["lead_vocals"].isVisibleTo(dialog)


def test_cancel_enqueues_nothing(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    click(dialog.format.button("mp3"))
    click(dialog.buttons.button(dialog.buttons.StandardButton.Cancel))
    qtbot.waitUntil(lambda: not dialog.isVisible())
    assert window.queue.last_job(window.work_view.paths.root, "export-audio") is None


def test_the_dialog_validates_what_is_chosen(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    tick(dialog.mix_check)
    assert dialog.error_label.text() == "Choose the mix or at least one track"
    assert not dialog.export_button.isEnabled()
    tick(dialog.track_checks["bass"])
    assert dialog.export_button.isEnabled() and not dialog.error_label.isVisible()
    replace_text(dialog.folder_edit, "relative/folder")
    assert "Choose the folder" in dialog.error_label.text() and not dialog.export_button.isEnabled()
    replace_text(dialog.folder_edit, str(Path.home()))
    assert "not the home folder itself" in dialog.error_label.text()
    replace_text(dialog.folder_edit, str(music_folder()))
    replace_text(dialog.name_edit, " / ")
    assert dialog.error_label.text() == "Write a name for the files" and not dialog.export_button.isEnabled()


def test_right_click_returns_each_control_to_its_default(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    click(dialog.format.button("flac"))
    tick(dialog.mix_check)
    tick(dialog.track_checks["bass"])
    replace_text(dialog.name_edit, "other")
    replace_text(dialog.folder_edit, "/tmp/other")
    for widget in (dialog.format, dialog.mix_check, dialog.track_checks["bass"], dialog.name_edit,
                   dialog.folder_edit):
        right_click(widget)
    assert dialog.format.current() == "wav" and dialog.mix_check.isChecked()
    assert not dialog.track_checks["bass"].isChecked()
    assert dialog.name_edit.text() == default_name("Test", music_folder())
    assert dialog.folder_edit.text() == str(music_folder())


def test_export_the_mix_and_a_track_as_flac_runs_the_job_and_writes_the_files(qtbot, window, band_work, tmp_path):
    write_original_audio(band_work)
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog_from_work_panel(qtbot, window)
    click(dialog.format.button("flac"))
    tick(dialog.track_checks["bass"])
    out = tmp_path / "output"
    replace_text(dialog.folder_edit, str(out))
    replace_text(dialog.name_edit, "song")
    click(dialog.export_button)
    qtbot.waitUntil(lambda: not dialog.isVisible())
    job = window.queue.last_job(window.work_view.paths.root, "export-audio")
    assert job is not None and job.label.startswith("Export audio: ")
    arguments = job.arguments
    assert arguments[arguments.index("--format") + 1] == "flac" and "--mix" in arguments
    assert [arguments[index + 1] for index, item in enumerate(arguments) if item == "--track"] == ["bass"]
    qtbot.waitUntil(lambda: job.status in (JobStatus.DONE, JobStatus.FAILED), timeout=120000)
    assert job.status == JobStatus.DONE, job.log[-2000:]
    assert sorted(path.name for path in out.iterdir()) == ["song - Bass.flac", "song.flac"]
    assert soundfile.info(str(out / "song.flac")).duration == pytest.approx(20.0, abs=0.2)


def test_the_loop_range_exports_only_the_loop(qtbot, window, band_work, tmp_path):
    write_original_audio(band_work)
    open_band_work(qtbot, window, band_work)
    controller = window.work_view.controller
    controller.loop_start, controller.loop_end = 2.0, 4.0
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert dialog.range.button("loop").isEnabled()
    click(dialog.range.button("loop"))
    replace_text(dialog.folder_edit, str(tmp_path / "output"))
    click(dialog.export_button)
    job = window.queue.last_job(window.work_view.paths.root, "export-audio")
    qtbot.waitUntil(lambda: job.status in (JobStatus.DONE, JobStatus.FAILED), timeout=120000)
    assert job.status == JobStatus.DONE, job.log[-2000:]
    (written,) = list((tmp_path / "output").iterdir())
    assert soundfile.info(str(written)).duration == pytest.approx(2.0, abs=0.1)


def test_ctrl_shift_e_opens_the_dialog(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    QTest.keyClick(window, Qt.Key.Key_E, CONTROL_SHIFT)
    qtbot.waitUntil(lambda: view.audio_export_dialog is not None and view.audio_export_dialog.isVisible())


def test_the_command_palette_opens_the_dialog(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    run_from_palette(window, "export audio", "Export audio")
    qtbot.waitUntil(lambda: view.audio_export_dialog is not None and view.audio_export_dialog.isVisible())
