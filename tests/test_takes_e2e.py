"""Recording yourself playing with real clicks on the whole window: the real player (mpv with ao=null and the
mixer with the null output of conftest.py) and a fake microphone (tests/fake_audio_input.py) that delivers a tone in
real time. 2 takes are recorded, renamed, muted, soloed and their volume moved, one is deleted with its confirmation
and the exported MP4 carries the tone of the one left. No test opens a real microphone or speaker."""
from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fake_audio_input import FakeInputBackend
from fake_camera import FAKE_CAMERA, FakeCameraBackend
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QInputDialog, QLabel, QMessageBox
from test_curation_palette_e2e import run_from_palette
from test_export_dialog_e2e import open_dialog_from_work_panel, replace_text
from test_mix_ui_e2e import click, drag_slider, right_click
from video_work import make_video_work

from zapada.app import main_window
from zapada.app.export.video_export import TAKE_VIDEO_CORNERS, build_arguments
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_export
from zapada.app.work import work_view as work_view_module
from zapada.audio.audio_input import AudioInput
from zapada.audio.takes import read_takes

pytestmark = pytest.mark.usefixtures("process_pool")

INPUT_RATE = 48_000
SECONDS = 5.0
TONE_HZ = 880.0
TAKE_SECONDS = 0.8
CHUNK_SECONDS = 0.1
LATENCY_MS = 40.0
PALETTE_LABEL = "Record a take: start or stop"


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def backend() -> FakeInputBackend:
    return FakeInputBackend(sample_rate=INPUT_RATE)


@pytest.fixture
def camera() -> FakeCameraBackend:
    return FakeCameraBackend()


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch, backend, camera):
    monkeypatch.setattr(work_export, "export_arguments",
                        lambda request: build_arguments(replace(request, encoder="libx264", workers=2)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    settings.input_latency_ms = LATENCY_MS
    window = main_window.MainWindow(settings, AudioInput(backend), camera)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=20000)
    window.work_view.shutdown()
    window.audio_input.close()


def tone(seconds: float, start: float) -> np.ndarray:
    time = start + np.arange(round(seconds * INPUT_RATE)) / INPUT_RATE
    return (0.5 * np.sin(2 * np.pi * TONE_HZ * time)).astype(np.float32)


def play_into_microphone(qtbot, backend, seconds: float = TAKE_SECONDS) -> None:
    """Plays a tone into the fake microphone in real time, in 0.1 s blocks (the clock of the work runs meanwhile)."""
    played = 0.0
    while played < seconds - 1e-9:
        backend.active_stream.push(tone(CHUNK_SECONDS, played))
        played += CHUNK_SECONDS
        qtbot.wait(round(CHUNK_SECONDS * 1000))


def answer_confirmation(answer: QMessageBox.StandardButton) -> None:
    """Answers the modal question that opens, as soon as the event loop shows it."""
    def respond() -> None:
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox), box
        QTest.mouseClick(box.button(answer), Qt.MouseButton.LeftButton)

    QTimer.singleShot(150, respond)


def record_a_take(qtbot, window, backend) -> None:
    view = window.work_view
    bar = view.recording_bar
    count = len(read_takes(view.paths))
    click(bar.record_button)
    qtbot.waitUntil(lambda: view.takes.is_recording(), timeout=5000)
    assert backend.running_streams == 1 and bar.record_button.isChecked()
    play_into_microphone(qtbot, backend)
    click(bar.record_button)
    qtbot.waitUntil(lambda: len(read_takes(view.paths)) == count + 1, timeout=10000)
    # The track stays armed, so its level meter keeps the input open.
    assert backend.running_streams == 1 and not view.takes.is_recording()


def lane_header(window, term: str):
    return window.work_view.multitrack.view.headers[term]


def open_track_menu(window, term: str):
    """Right click on the lane header of a recorded track; returns its menu."""
    header = lane_header(window, term)
    center = QPoint(header.width() // 2, header.height() // 2)
    QApplication.sendEvent(header, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center,
                                                     header.mapToGlobal(center)))
    menu = window.work_view.recorded_tracks.menu
    assert menu is not None and menu.isVisible()
    return menu


def menu_action(menu, text: str):
    return next(action for action in menu.actions() if action.text() == text)


def click_menu_action(menu, text: str) -> None:
    """A real click on an entry of a menu that is open."""
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     menu.actionGeometry(menu_action(menu, text)).center())


def choose_in_submenu(window, term: str, submenu_text: str, entry_text: str) -> None:
    """Opens the menu of the track and chooses `entry_text` inside the submenu `submenu_text`."""
    menu = open_track_menu(window, term)
    submenu = menu_action(menu, submenu_text).menu()
    menu_action(submenu, entry_text).trigger()
    menu.close()


def exported_samples(path: Path, sample_rate: int = 44_100) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sample_rate), "-f",
                          "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def band_level(samples: np.ndarray, start: float, end: float, sample_rate: int = 44_100) -> float:
    """The amplitude of the recorded tone (880 Hz) between `start` and `end`: no track of the work sounds at that
    frequency."""
    segment = samples[round(start * sample_rate):round(end * sample_rate)]
    time = np.arange(len(segment)) / sample_rate
    return float(abs(np.sum(segment * np.exp(-2j * np.pi * TONE_HZ * time))) * 2 / max(len(segment), 1))


def test_recording_two_versions_editing_them_and_exporting_the_one_that_stays(
        qtbot, window, backend, tmp_path, monkeypatch):
    root = make_video_work(tmp_path / "obra", SECONDS, stage=[{"viewer": "piano", "part": ""}]).root
    window.open_work(root)
    view = window.work_view
    controller = view.controller
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(controller.is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: controller.clock.duration > SECONDS - 1, timeout=15000)
    view.sidebar.show_page("tracks")
    bar = view.recording_bar
    assert bar.isVisible() and bar.record_button.isEnabled() and not bar.rows and not read_takes(view.paths)

    # At another speed the take would be out of time: it explains why and, if cancelled, does not open the microphone.
    controller.set_speed_percent(80)
    assert bar.reason_label.isVisible() and "100 %" in bar.reason_label.text()
    answer_confirmation(QMessageBox.StandardButton.Cancel)
    click(bar.record_button)
    assert backend.running_streams == 0
    assert not view.takes.is_recording()
    controller.set_speed_percent(100)

    # Version 1, with the button (it adds the track "My take 1" and arms it); version 2 of the same track, from the
    # command palette and closed with the button.
    record_a_take(qtbot, window, backend)
    first = read_takes(view.paths)[0]
    assert first.name == "Take 1" and first.latency_ms == LATENCY_MS and first.sample_rate == 44_100
    assert (view.paths.takes_dir / first.file).is_file()
    term = view.takes.takes().tracks[0].term
    assert list(bar.rows) == [term] and term in view.multitrack.view.headers
    controller.seek(2.0)
    run_from_palette(window, "record a take", PALETTE_LABEL)
    qtbot.waitUntil(lambda: view.takes.is_recording(), timeout=5000)
    play_into_microphone(qtbot, backend)
    click(bar.record_button)
    qtbot.waitUntil(lambda: len(read_takes(view.paths)) == 2, timeout=10000)
    takes = read_takes(view.paths)
    assert [take.name for take in takes] == ["Take 1", "Take 2"] and takes[0].track == takes[1].track
    assert takes[1].start_seconds > takes[0].start_seconds + 1.0
    assert not controller.is_original_active()
    assert len(view.takes.takes().tracks) == 1 and view.takes.takes().tracks[0].active_take == takes[1].id

    # Versions: the one that sounds is chosen in the menu of the track.
    choose_in_submenu(window, term, "Versions", "Take 1")
    qtbot.waitUntil(lambda: view.takes.takes().tracks[0].active_take == takes[0].id, timeout=5000)

    # Rename from the menu: the name goes to takes.json and to the lane.
    menu = open_track_menu(window, term)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Estribillo", True))
    click_menu_action(menu, "Rename...")
    qtbot.waitUntil(lambda: view.takes.takes().tracks[0].name == "Estribillo", timeout=5000)
    assert bar.rows[term].name_label.text() == "Estribillo"

    # Mute, solo and volume of the lane: they reach the player; the right click resets them.
    header = lane_header(window, term)
    click(header.mute_button)
    assert controller.mix_state().tracks[term].is_muted
    right_click(header.mute_button)
    assert not header.mute_button.isChecked() and term not in controller.mix_state().tracks
    click(header.solo_button)
    assert controller.mix_state().tracks[term].is_soloed
    right_click(header.solo_button)
    assert not controller.mix_state().tracks
    drag_slider(header.volume.slider, 40)
    assert abs(controller.mix_state().tracks[term].volume_percent - 40) <= 2
    right_click(header.volume.slider)
    assert header.volume.slider.value() == 100 and term not in controller.mix_state().tracks
    assert term in set(controller.known_track_ids())

    # Deleting a version asks for confirmation: "No" keeps it, "Yes" removes it from takes.json and from the disk.
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    choose_in_submenu(window, term, "Delete version", "Take 2")
    assert len(read_takes(view.paths)) == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    choose_in_submenu(window, term, "Delete version", "Take 2")
    qtbot.waitUntil(lambda: len(read_takes(view.paths)) == 1, timeout=5000)
    assert [take.id for take in read_takes(view.paths)] == [takes[0].id]
    # The file goes once the mixer has let go of it (at once on POSIX, after the swap of sources on Windows).
    qtbot.waitUntil(lambda: not (view.paths.takes_dir / takes[1].file).exists(), timeout=5000)

    # The MP4 exported from the dialog carries the take left, at the second it was played.
    controller.pause()
    dialog = open_dialog_from_work_panel(qtbot, window)
    output = tmp_path / "videos" / "con-toma.mp4"
    replace_text(dialog.output_edit, str(output))
    click(dialog.export_button)
    qtbot.waitUntil(lambda: not dialog.isVisible())
    job = window.queue.last_job(root, "export-video")
    assert job is not None
    qtbot.waitUntil(lambda: job.status in (JobStatus.DONE, JobStatus.FAILED), timeout=180000)
    assert job.status == JobStatus.DONE, job.log[-2000:]
    samples = exported_samples(output)
    start, end = takes[0].start_seconds, takes[0].start_seconds + takes[0].duration_seconds
    inside = band_level(samples, start + 0.1, end - 0.1)
    outside = band_level(samples, end + 0.3, end + 1.0)
    assert inside > 0.05 > outside * 5, (inside, outside)
    assert json.loads((view.paths.takes_file).read_text(encoding="utf-8"))["version"] == 2


def exported_channel(path: Path, channel: int, sample_rate: int = 44_100) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-af", f"pan=mono|c0=c{channel}", "-ar",
                          str(sample_rate), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def pixel_at(path: Path, seconds: float, x: int, y: int) -> tuple[int, int, int]:
    """The color (R, G, B) of a point of the frame closest to `seconds` of the exported MP4."""
    result = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(path), "-frames:v", "1",
                             "-vf", f"format=rgb24,crop=1:1:{x}:{y}", "-f", "rawvideo", "-"],
                            capture_output=True, check=False)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    raw = result.stdout
    assert len(raw) == 3, f"no frame at {seconds}"
    return raw[0], raw[1], raw[2]


def is_camera_green(color: tuple[int, int, int]) -> bool:
    red, green, blue = color
    return green > 180 and red < 90 and blue < 90


def test_recording_with_the_camera_panning_it_and_exporting_the_box(qtbot, window, backend, camera, tmp_path):
    root = make_video_work(tmp_path / "obra", SECONDS, stage=[{"viewer": "piano", "part": ""}]).root
    window.open_work(root)
    view = window.work_view
    controller = view.controller
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(controller.is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: controller.clock.duration > SECONDS - 1, timeout=15000)
    view.sidebar.show_page("tracks")
    strip = view.recording_bar

    # The camera is chosen in the combo; the right click goes back to "no camera"; without one, the take has no video.
    assert strip.camera_row.isVisible() and strip.camera_combo.currentIndex() == 0
    controller.seek(1.0)
    record_a_take(qtbot, window, backend)
    assert not read_takes(view.paths)[0].has_video and not camera.started
    strip.camera_combo.setCurrentIndex(1)
    strip.camera_combo.activated.emit(1)
    assert view.settings.take_camera_id == FAKE_CAMERA.id
    right_click(strip.camera_combo)
    assert strip.camera_combo.currentIndex() == 0 and view.settings.take_camera_id == ""
    strip.camera_combo.setCurrentIndex(1)
    strip.camera_combo.activated.emit(1)

    # With the camera chosen, the take saves its video next to the audio, with the start shifted by the latency.
    # After the first take the work keeps playing and its clock runs between the jump and the record click: it is paused
    # first so the position where the video starts is exactly the jump and does not depend on the load of the machine.
    if not controller.is_paused():
        controller.toggle_pause()
    qtbot.waitUntil(controller.is_paused, timeout=5000)
    controller.seek(2.0)
    record_a_take(qtbot, window, backend)
    assert camera.started == [FAKE_CAMERA.id]
    takes = read_takes(view.paths)
    take = takes[1]
    video_path = view.paths.takes_dir / take.video_file
    assert take.has_video and video_path.is_file() and take.video_file == f"{take.id}.mp4"
    assert 1.9 < take.video_start_seconds < 2.4 and abs(take.video_start_seconds - 2.0) > LATENCY_MS / 1000 - 0.03
    assert not list(view.paths.takes_dir.glob(".recording-video*"))

    # A camera that does not open does not stop the take: it keeps the audio only and says so.
    camera.is_broken = True
    posted: list[str] = []
    view.message_posted.connect(posted.append)
    record_a_take(qtbot, window, backend)
    assert not read_takes(view.paths)[2].has_video and any("camera" in text.lower() for text in posted)
    camera.is_broken = False

    # Pan of the track: a click at the left end, the right click centers it, and left again.
    term = view.takes.takes().tracks[0].term
    header = lane_header(window, term)
    left_edge = QPoint(header.pan.MARGIN, header.pan.height() // 2)
    click(header.pan, left_edge)
    assert controller.mix_state().tracks[term].pan_percent == -100
    right_click(header.pan)
    assert header.pan.value() == 0 and term not in controller.mix_state().tracks
    click(header.pan, left_edge)
    assert controller.mix_state().tracks[term].pan_percent == -100
    # The version with the video is the one that sounds.
    choose_in_submenu(window, term, "Versions", take.name)
    qtbot.waitUntil(lambda: view.takes.takes().tracks[0].active_take == take.id, timeout=5000)

    # The dialog: the check box and the corner apply to the request, and the right click resets them.
    controller.pause()
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert dialog.take_video_check.isEnabled() and not dialog.take_video_corner.isEnabled()
    assert dialog.request().take_video_corner == ""
    click(dialog.take_video_check)
    assert dialog.take_video_corner.isEnabled() and dialog.request().take_video_corner == "bottom-right"
    click(dialog.take_video_corner.button("top-left"))
    assert dialog.request().take_video_corner == "top-left"
    right_click(dialog.take_video_corner)
    assert dialog.take_video_corner.current() == "bottom-right"
    assert set(TAKE_VIDEO_CORNERS) == {"bottom-right", "bottom-left", "top-right", "top-left"}
    output = tmp_path / "videos" / "con-recuadro.mp4"
    replace_text(dialog.output_edit, str(output))
    click(dialog.export_button)
    qtbot.waitUntil(lambda: not dialog.isVisible())
    job = window.queue.last_job(root, "export-video")
    assert job is not None
    qtbot.waitUntil(lambda: job.status in (JobStatus.DONE, JobStatus.FAILED), timeout=180000)
    assert job.status == JobStatus.DONE, job.log[-2000:]

    # Frames: the box (bottom right) is the green of the camera while the video lasts and not before or after.
    seconds = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video_path)],
        capture_output=True, text=True, check=True).stdout)
    probe = (1594, 826)
    assert is_camera_green(pixel_at(output, take.video_start_seconds + 0.3, *probe))
    assert not is_camera_green(pixel_at(output, take.video_start_seconds - 0.4, *probe))
    assert not is_camera_green(pixel_at(output, take.video_start_seconds + seconds + 0.5, *probe))

    # Exported pan: the tone of the take sounds on the left and not on the right.
    start, end = take.start_seconds + 0.1, take.start_seconds + take.duration_seconds - 0.1
    assert band_level(exported_channel(output, 0), start, end) > 0.03
    assert band_level(exported_channel(output, 1), start, end) < 0.01


def open_ready_work(qtbot, window, tmp_path):
    root = make_video_work(tmp_path / "obra", SECONDS, stage=[{"viewer": "piano", "part": ""}]).root
    window.open_work(root)
    view = window.work_view
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(view.controller.is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: view.controller.clock.duration > SECONDS - 1, timeout=15000)
    return view


def cancel_jobs(qtbot, window) -> None:
    """The window asks before closing with jobs in progress: the test ends them first."""
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.has_active_jobs(), timeout=20000)


def add_recordable_track(qtbot, window, name: str, instrument_index: int, instrument_id: str = "") -> None:
    """Clicks "+ Recordable track" in the multitrack bar and fills the dialog it opens (the instrument by its id when
    given, otherwise by its place in the list)."""
    def fill() -> None:
        dialog = QApplication.activeModalWidget()
        assert dialog is not None and dialog.objectName() == "RecordableTrackDialog", dialog
        replace_text(dialog.name_edit, name)
        dialog.instrument_combo.setCurrentIndex(
            dialog.instrument_combo.findData(instrument_id) if instrument_id else instrument_index)
        click(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok))

    button = window.work_view.multitrack.view.add_track_button
    assert button.isVisible() and button.text() == "+ Recordable track"
    QTimer.singleShot(150, fill)
    click(button)
    qtbot.waitUntil(lambda: bool(window.work_view.takes.takes().tracks), timeout=5000)


def test_a_recordable_track_is_added_armed_and_the_r_button_arms_and_disarms_it(qtbot, window, backend, tmp_path):
    view = open_ready_work(qtbot, window, tmp_path)
    add_recordable_track(qtbot, window, "Mi guitarra", 1)
    track = view.takes.takes().tracks[0]
    assert track.name == "Mi guitarra" and track.instrument and view.takes.armed_term() == track.term
    section = view.multitrack
    header = lane_header(window, track.term)
    assert header.arm_button.isChecked() and header.name_label.text() == "Mi guitarra"
    assert section.view.canvas.lane_at(header.y() + 1) is not None
    assert next(lane for lane in section.view.canvas.lanes if lane.track == track.term).is_armed
    assert view.recording_bar.rows[track.term].arm_button.isChecked()
    assert section.dock.strips[track.term].arm_button.isChecked()
    # The armed track listens to the microphone and shows its level on the 3 places.
    assert backend.running_streams == 1
    backend.active_stream.push(tone(0.2, 0.0))
    qtbot.waitUntil(lambda: header.input_level.level() > 0.1, timeout=3000)
    assert view.recording_bar.rows[track.term].level.level() > 0.1

    # R on the lane header disarms; on the row of the Tracks panel arms again; on the strip of the mixer disarms.
    click(header.arm_button)
    assert view.takes.armed_term() == "" and not header.arm_button.isChecked() and backend.running_streams == 0
    assert not view.recording_bar.rows[track.term].arm_button.isChecked()
    click(view.recording_bar.rows[track.term].arm_button)
    assert view.takes.armed_term() == track.term and header.arm_button.isChecked()
    view.set_mixer_open(True)
    click(section.dock.strips[track.term].arm_button)
    assert view.takes.armed_term() == "" and not header.arm_button.isChecked()


def test_recording_shows_the_banner_the_red_lane_and_the_live_waveform_and_ends_with_a_toast(
        qtbot, window, backend, tmp_path, monkeypatch):
    view = open_ready_work(qtbot, window, tmp_path)
    add_recordable_track(qtbot, window, "Voz", 1)
    track = view.takes.takes().tracks[0]
    section = view.multitrack
    banner, canvas = section.view.recording_banner, section.view.canvas
    assert not banner.isVisible() and canvas.recording is None
    view.controller.seek(1.0)
    click(view.recording_bar.record_button)
    qtbot.waitUntil(view.takes.is_recording, timeout=5000)
    play_into_microphone(qtbot, backend, 1.3)
    assert banner.isVisible() and "Voz" in banner.message_label.text() and banner.elapsed_label.text() != "0:00"
    assert canvas.recording is not None and canvas.recording.term == track.term and canvas.recording.peaks.size > 0
    assert max(canvas.recording.peaks) > 0.2
    # The armed header is tinted red, the bar stays on one line (its less needed texts hide) and the record button of
    # the bar says Stop with the time.
    assert section.view.headers[track.term].property("armed") is True
    assert not section.view.count_label.isVisible() and not section.view.height_caption.isVisible()
    assert view.recording_bar.record_button.text().startswith("Stop ")
    # Stop with the button of the banner.
    click(banner.stop_button)
    qtbot.waitUntil(lambda: not view.takes.is_recording() and len(read_takes(view.paths)) == 1, timeout=10000)
    assert not banner.isVisible() and canvas.recording is None and section.view.count_label.isVisible()
    # One version, one text: the row of the Tracks panel shows the count, not the empty text, and no stale row stays.
    row = view.recording_bar.rows[track.term]
    assert "1 version" in row.detail_label.text() and "Nothing recorded" not in row.detail_label.text()
    qtbot.waitUntil(lambda: len([child for child in view.recording_bar.findChildren(type(row))
                                 if not child.isHidden()]) == 1, timeout=3000)

    # The toast says where it was saved and offers to show the folder and to transcribe it.
    toast = window.toasts.toasts()[-1]
    assert any(label.text() == "Saved in Voz" for label in toast.findChildren(QLabel))
    assert [button.text() for button in toast.action_buttons] == ["Show in folder", "Transcribe"]
    opened: list[str] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    click(toast.action_buttons[0])
    assert [Path(path) for path in opened] == [view.paths.takes_dir]
    jobs_before = len(window.queue.jobs)
    click(toast.action_buttons[1])
    qtbot.waitUntil(lambda: len(window.queue.jobs) == jobs_before + 1, timeout=5000)
    cancel_jobs(qtbot, window)


def test_the_menu_of_a_recorded_track_sets_the_instrument_transcribes_and_removes_it_with_confirmation(
        qtbot, window, backend, tmp_path, monkeypatch):
    view = open_ready_work(qtbot, window, tmp_path)
    add_recordable_track(qtbot, window, "Bajo", 0)
    track = view.takes.takes().tracks[0]
    record_a_take(qtbot, window, backend)
    menu = open_track_menu(window, track.term)
    assert not menu_action(menu, "Transcribe notes").isEnabled() or not track.instrument
    assert menu_action(menu, "Show in folder").isEnabled()
    menu.close()

    # The instrument is chosen in the menu; with it the track can be transcribed and the job is queued.
    instrument_menu = menu_action(open_track_menu(window, track.term), "Instrument").menu()
    family_menu = next(action for action in instrument_menu.actions() if action.menu() is not None).menu()
    family_menu.actions()[0].trigger()
    qtbot.waitUntil(lambda: bool(view.takes.takes().tracks[0].instrument), timeout=5000)
    jobs_before = len(window.queue.jobs)
    menu = open_track_menu(window, track.term)
    click_menu_action(menu, "Transcribe notes")
    qtbot.waitUntil(lambda: len(window.queue.jobs) == jobs_before + 1, timeout=5000)
    cancel_jobs(qtbot, window)

    # Removing asks first: "No" keeps the track and its files, "Yes" removes both.
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    click_menu_action(open_track_menu(window, track.term), "Remove track...")
    assert view.takes.takes().tracks and read_takes(view.paths)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    click_menu_action(open_track_menu(window, track.term), "Remove track...")
    qtbot.waitUntil(lambda: not view.takes.takes().tracks, timeout=5000)
    assert not read_takes(view.paths) and track.term not in view.multitrack.view.headers
    assert not view.recording_bar.rows


def lyrics_jobs(window) -> list:
    return [job for job in window.queue.jobs if job.arguments[0] == "lyrics"]


def test_the_menu_offers_lyrics_for_a_voice_track_only_and_queues_the_lyrics_of_that_track(
        qtbot, window, backend, tmp_path):
    view = open_ready_work(qtbot, window, tmp_path)
    add_recordable_track(qtbot, window, "Guitar", 0, "guitar")
    add_recordable_track(qtbot, window, "Singer", 0, "tenor")
    guitar, singer = view.takes.takes().tracks
    menu = open_track_menu(window, guitar.term)
    assert [action.text() for action in menu.actions()].count("Transcribe lyrics") == 0
    menu.close()
    # Without a take there is nothing to transcribe yet: the entry shows disabled.
    menu = open_track_menu(window, singer.term)
    assert not menu_action(menu, "Transcribe lyrics").isEnabled()
    menu.close()
    assert view.takes.armed_term() == singer.term
    record_a_take(qtbot, window, backend)
    menu = open_track_menu(window, singer.term)
    assert menu_action(menu, "Transcribe lyrics").isEnabled()
    click_menu_action(menu, "Transcribe lyrics")
    qtbot.waitUntil(lambda: len(lyrics_jobs(window)) == 1, timeout=5000)
    job = lyrics_jobs(window)[0]
    assert job.arguments[2:] == ["--track", singer.term] and job.stage == "lyrics-track"
    assert "--replace-edited" not in job.arguments
    cancel_jobs(qtbot, window)


@pytest.mark.parametrize("instrument, expected_lyrics_jobs", [("tenor", 1), ("guitar", 0)])
def test_the_toast_transcribes_the_notes_and_also_the_lyrics_of_a_voice_track(
        qtbot, window, backend, tmp_path, instrument, expected_lyrics_jobs):
    view = open_ready_work(qtbot, window, tmp_path)
    add_recordable_track(qtbot, window, "Track", 0, instrument)
    track = view.takes.takes().tracks[0]
    record_a_take(qtbot, window, backend)
    toast = window.toasts.toasts()[-1]
    jobs_before = len(window.queue.jobs)
    click(toast.action_buttons[1])
    qtbot.waitUntil(lambda: len(window.queue.jobs) == jobs_before + 1 + expected_lyrics_jobs, timeout=5000)
    assert len(lyrics_jobs(window)) == expected_lyrics_jobs
    assert all(job.arguments[2:] == ["--track", track.term] for job in lyrics_jobs(window))
    cancel_jobs(qtbot, window)
