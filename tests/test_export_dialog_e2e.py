"""Export video with real clicks on the whole window: the Export panel button and Ctrl+Alt+E open the
dialog; orientation, frames per second, the layout with the band of the viewers, the second viewer with its part, the
format, the watermark and the destination are chosen; the export-video job really runs (with the software H.264
encoder) and shows in the jobs panel until Done. Without a video, the layouts that need it are turned off with their
reason, and the dialog does not let you export 2 equal viewers or to the root of the home folder.

The mix player is a double (tests/mix_player_double.py): nothing opens a sound device."""
from __future__ import annotations

import functools
import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel
from ui_clicks import click
from video_work import make_video_work

from zapada.app import main_window
from zapada.app.dialogs.export_common import videos_folder
from zapada.app.export.video_export import build_arguments
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_export
from zapada.app.work import work_view as work_view_module
from zapada.app.work.work_view import WorkView
from zapada.runtime.video_encoders import OPENH264_ENCODER, is_encoder_working, listed_encoders
from zapada.works.view_state import VIEW_FILE_NAME, StageSlot, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton
STAGE = [{"viewer": "piano", "part": ""}, {"viewer": "tablature", "part": "bass"}]


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    # The job really runs, with OpenH264 and 2 drawing processes: the test does not take the shared GPU.
    monkeypatch.setattr(work_export, "export_arguments",
                        lambda request: build_arguments(replace(request, encoder=OPENH264_ENCODER, workers=2)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=20000)
    window.work_view.shutdown()


def open_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.wait(100)


def choose_in_combo(qtbot, combo: QComboBox, value: str) -> None:
    """Opens the combo list with a click, goes down or up with the arrows to the option and chooses it with Enter (a
    click
    right after the list opens is ignored by Qt during the double-click interval, and waiting closes the list in
    offscreen;
    the arrows skip the disabled options, like the staff)."""
    click(combo)
    popup = combo.view()
    assert popup.isVisible()
    target = combo.findData(value)
    key = Qt.Key.Key_Down if target > combo.currentIndex() else Qt.Key.Key_Up
    for _ in range(combo.count()):
        if popup.currentIndex().row() == target:
            break
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: combo.currentData() == value)


def replace_text(line_edit, text: str) -> None:
    click(line_edit)
    QTest.keyClick(line_edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(line_edit, text)


def open_dialog_from_work_panel(qtbot, window):
    view = window.work_view
    view.sidebar.show_page("export")
    click(view.export_panel.export_video_button)
    qtbot.waitUntil(lambda: view.export_dialog is not None and view.export_dialog.isVisible())
    return view.export_dialog


def probe(path: Path) -> dict:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                             "stream=codec_type,codec_name,width,height,r_frame_rate", "-show_entries",
                             "format=duration", "-of", "json", str(path)], capture_output=True, text=True,
                            check=False)
    assert result.returncode == 0, (path, path.exists() and path.stat().st_size, result.stderr)
    return json.loads(result.stdout)


def test_exporting_a_video_from_the_work_panel_until_done_in_the_jobs_panel(qtbot, window, tmp_path):
    if OPENH264_ENCODER not in listed_encoders() or not is_encoder_working(OPENH264_ENCODER):
        pytest.skip("this FFmpeg has no working OpenH264 (the app's LGPL FFmpeg has it)")
    work = make_video_work(tmp_path / "work", 3.0, with_video=True, stage=STAGE)
    open_work(qtbot, window, work.root)
    # Opening a work with another falling-view lookahead does not overwrite the viewers saved in view.json.
    assert window.work_view.stage.slots == (StageSlot("piano"), StageSlot("tablature", "bass"))
    assert read_view_file(work.transcription_dir / VIEW_FILE_NAME).stage_slots == window.work_view.stage.slots
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert dialog.top_viewer.viewer() == "piano" and dialog.top_viewer.track() == "piano"
    assert dialog.bottom_viewer.viewer() == "tablature" and dialog.bottom_viewer.track() == "bass"
    # All the viewers of the catalog can be exported, the staff and the song viewers included.
    combo = dialog.top_viewer.viewer_combo
    for viewer in ("staff", "drum-kit", "voice", "karaoke"):
        item = combo.model().item(combo.findData(viewer))
        assert item.isEnabled() and item.text() and not item.toolTip(), viewer
    # With a video: the viewers over it, at the bottom, medium, compatible format and the watermark on.
    assert dialog.layout_choice.current() == "overlay" and dialog.overlay_row.isEnabled()
    assert (dialog.overlay_position.current(), dialog.overlay_size.current()) == ("bottom", "medium")
    assert dialog.video_format.current() == "h264" and dialog.watermark_check.isChecked()
    assert not dialog.range.button("loop").isEnabled()
    assert dialog.output_edit.text() == str(videos_folder() / "Test.mp4")
    # The size is chosen in landscape: in portrait the band fills what the 16:9 video leaves and it is off.
    click(dialog.overlay_size.button("large"))
    click(dialog.orientation.button("portrait"))
    click(dialog.fps.button("60"))
    choose_in_combo(qtbot, dialog.bottom_viewer.viewer_combo, "roll")
    choose_in_combo(qtbot, dialog.bottom_viewer.part_combo, "bass")
    click(dialog.layout_choice.button("viewers"))
    assert not dialog.overlay_row.isEnabled()
    click(dialog.layout_choice.button("overlay"))
    click(dialog.overlay_position.button("top"))
    assert not dialog.overlay_size.isEnabled()
    click(dialog.watermark_check)
    output = tmp_path / "videos" / "karaoke.mp4"
    replace_text(dialog.output_edit, str(output))
    assert dialog.export_button.isEnabled() and not dialog.error_label.isVisible()
    click(dialog.export_button)
    qtbot.waitUntil(lambda: not dialog.isVisible())
    job = window.queue.last_job(work.root, "export-video")
    assert job is not None and job.label == "Export video: Test"
    arguments = job.arguments
    for flag, value in (("--orientation", "portrait"), ("--fps", "60"), ("--output", str(output)),
                        ("--speed", "1.0"), ("--encoder", OPENH264_ENCODER), ("--layout", "overlay"),
                        ("--overlay-position", "top"), ("--overlay-size", "large"), ("--format", "h264")):
        assert arguments[arguments.index(flag) + 1] == value
    assert [arguments[index + 1] for index, item in enumerate(arguments) if item == "--viewer"] == [
        "piano:piano", "roll:bass"]
    assert "--no-watermark" in arguments and "--original-audio" in arguments
    # The karaoke comes out with the look of the app settings (here, the factory one).
    assert "current_size=28" in arguments and "fill_color=#ffd166" in arguments
    window.jobs_dock.show()
    row = window.jobs_panel.pipeline_view.rows["export-video"]
    qtbot.waitUntil(lambda: row.isVisibleTo(window.jobs_panel), timeout=10000)
    qtbot.waitUntil(lambda: job.status != JobStatus.QUEUED, timeout=10000)
    qtbot.waitUntil(lambda: job.status in (JobStatus.DONE, JobStatus.FAILED), timeout=180000)
    assert job.status == JobStatus.DONE, job.log[-2000:]
    qtbot.waitUntil(lambda: row.status.text().startswith("Done"), timeout=5000)
    streams = {stream["codec_type"]: stream for stream in probe(output)["streams"]}
    assert (streams["video"]["width"], streams["video"]["height"], streams["video"]["r_frame_rate"]) == (
        1080, 1920, "60/1")
    assert streams["audio"]["codec_name"] == "aac"
    assert float(probe(output)["format"]["duration"]) == pytest.approx(3.0, abs=0.05)


def test_ctrl_alt_e_opens_the_dialog_that_validates_viewers_and_destination_and_resets_to_default(
        qtbot, window, tmp_path):
    work = make_video_work(tmp_path / "work", 3.0, stage=STAGE)
    open_work(qtbot, window, work.root)
    view = window.work_view
    QTest.keyClick(window, Qt.Key.Key_E,
                   Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
    qtbot.waitUntil(lambda: view.export_dialog is not None and view.export_dialog.isVisible())
    dialog = view.export_dialog
    # Without a video only the viewers can be exported: the other layouts say why.
    assert dialog.layout_choice.current() == "viewers" and not dialog.overlay_row.isEnabled()
    for key in ("overlay", "video"):
        button = dialog.layout_choice.button(key)
        assert not button.isEnabled() and "no video" in button.toolTip()
    assert "the original recording" in dialog.audio_label.text() and "100% speed" in dialog.audio_label.text()
    choose_in_combo(qtbot, dialog.bottom_viewer.viewer_combo, "piano")
    assert dialog.error_label.text() == "Choose 2 different viewers" and not dialog.export_button.isEnabled()
    choose_in_combo(qtbot, dialog.bottom_viewer.viewer_combo, "")
    assert not dialog.bottom_viewer.part_combo.isEnabled() and dialog.export_button.isEnabled()
    for text in ("/", "videos/karaoke.mp4", str(videos_folder()) + "/"):
        replace_text(dialog.output_edit, text)
        assert dialog.error_label.text() == "Choose where to save the video" and not dialog.export_button.isEnabled()
    replace_text(dialog.output_edit, str(Path.home() / "video.mp4"))
    assert "not the home folder itself" in dialog.error_label.text() and not dialog.export_button.isEnabled()
    click(dialog.orientation.button("portrait"))
    click(dialog.video_format.button("av1"))
    click(dialog.watermark_check)
    assert dialog.request().video_format == "av1" and not dialog.request().has_watermark
    for widget in (dialog.orientation, dialog.bottom_viewer.viewer_combo, dialog.output_edit, dialog.video_format,
                   dialog.watermark_check):
        QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))
    assert dialog.orientation.current() == "landscape"
    assert dialog.video_format.current() == "h264" and dialog.watermark_check.isChecked()
    assert dialog.bottom_viewer.viewer() == "tablature" and dialog.bottom_viewer.track() == "bass"
    assert dialog.output_edit.text() == str(videos_folder() / "Test.mp4") and dialog.export_button.isEnabled()
    click(dialog.buttons.button(dialog.buttons.StandardButton.Cancel))
    assert window.queue.last_job(work.root, "export-video") is None


def test_video_only_leaves_the_viewers_out_and_the_reset_brings_the_overlay_back(qtbot, window, tmp_path):
    work = make_video_work(tmp_path / "work", 3.0, with_video=True, stage=STAGE)
    open_work(qtbot, window, work.root)
    dialog = open_dialog_from_work_panel(qtbot, window)
    choose_in_combo(qtbot, dialog.bottom_viewer.viewer_combo, "piano")
    assert dialog.error_label.text() == "Choose 2 different viewers" and not dialog.export_button.isEnabled()
    click(dialog.layout_choice.button("video"))
    # The viewers do not count in the video alone: their rows turn off and so does their error.
    assert not dialog.top_viewer.isEnabled() and not dialog.bottom_viewer.isEnabled()
    assert not dialog.overlay_row.isEnabled() and dialog.export_button.isEnabled()
    request = dialog.request()
    assert request.layout == "video" and request.viewers == []
    assert not dialog.overlay_position.button("left").isEnabled(), "the band options are off in the video alone"
    QApplication.sendEvent(dialog.layout_choice,
                           QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))
    assert dialog.layout_choice.current() == "overlay" and dialog.overlay_row.isEnabled()
    assert dialog.top_viewer.isEnabled() and not dialog.export_button.isEnabled()
    dialog.reject()


def test_in_portrait_the_band_fills_what_the_video_leaves_and_its_size_is_off(qtbot, window, tmp_path):
    work = make_video_work(tmp_path / "work", 3.0, with_video=True, stage=STAGE)
    open_work(qtbot, window, work.root)
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert dialog.context.video_size == (160, 90) and dialog.overlay_size.isEnabled()
    click(dialog.orientation.button("portrait"))
    assert not dialog.overlay_size.isEnabled() and dialog.overlay_note.isVisible()
    assert dialog.overlay_note.text() == "The viewers fill the space the video leaves."
    click(dialog.overlay_position.button("top"))
    assert not dialog.overlay_size.isEnabled()
    click(dialog.orientation.button("landscape"))
    assert dialog.overlay_size.isEnabled() and not dialog.overlay_note.isVisible()
    dialog.reject()


def test_the_band_stays_readable_and_off_the_sides_in_portrait(qtbot, window, tmp_path):
    work = make_video_work(tmp_path / "work", 3.0, with_video=True, stage=STAGE)
    open_work(qtbot, window, work.root)
    dialog = open_dialog_from_work_panel(qtbot, window)
    headers = [label.text() for label in dialog.viewer_header.findChildren(QLabel)]
    assert headers == ["Viewer", "Part"] and dialog.viewer_header.isVisible()
    assert not dialog.overlay_note.isVisible()
    # Piano and tablature do not fit in a Small band at the bottom: the dialog takes Medium and says so.
    click(dialog.overlay_size.button("small"))
    assert dialog.overlay_size.current() == "medium" and dialog.overlay_note.isVisible()
    assert "Medium band" in dialog.overlay_note.text()
    # On the right the 88 keys need the Large band.
    click(dialog.overlay_position.button("right"))
    assert dialog.overlay_size.current() == "large" and "Large band" in dialog.overlay_note.text()
    # With the roll alone the chosen Small fits and the note goes away.
    choose_in_combo(qtbot, dialog.top_viewer.viewer_combo, "roll")
    choose_in_combo(qtbot, dialog.bottom_viewer.viewer_combo, "")
    assert dialog.overlay_size.current() == "small" and not dialog.overlay_note.isVisible()
    # Portrait: no band on a side, with the reason; the band goes to the bottom and comes back in landscape.
    click(dialog.orientation.button("portrait"))
    for key in ("left", "right"):
        button = dialog.overlay_position.button(key)
        assert not button.isEnabled() and "too narrow" in button.toolTip()
    assert dialog.overlay_position.current() == "bottom" and dialog.request().overlay_position == "bottom"
    click(dialog.overlay_position.button("top"))
    click(dialog.orientation.button("landscape"))
    assert dialog.overlay_position.current() == "top" and dialog.overlay_position.button("right").isEnabled()
    QApplication.sendEvent(dialog.overlay_size,
                           QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))
    assert dialog.overlay_size.current() == "medium" and dialog.request().overlay_size == "medium"
    dialog.reject()


def test_dialog_texts_in_dark_theme_and_in_spanish(qtbot, dark_theme, window, tmp_path):
    """The dialog opens with the app theme (dark) and its texts follow the language (Spanish)."""
    work = make_video_work(tmp_path / "work", 3.0, with_video=True, stage=STAGE)
    open_work(qtbot, window, work.root)
    install_language("es")
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert dialog.windowTitle() == "Exportar video"
    assert dialog.export_button.text() == "Exportar"
    dialog.reject()
