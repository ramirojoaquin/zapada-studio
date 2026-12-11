"""Recording yourself playing with real clicks on the whole window (COMP-04): the real player (mpv with ao=null and the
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
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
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
    strip = window.work_view.takes_strip
    count = len(strip.rows)
    click(strip.record_button)
    qtbot.waitUntil(lambda: window.work_view.takes.is_recording(), timeout=5000)
    assert backend.running_streams == 1 and strip.record_button.isChecked() and strip.record_label.text()
    play_into_microphone(qtbot, backend)
    click(strip.record_button)
    qtbot.waitUntil(lambda: len(strip.rows) == count + 1, timeout=10000)
    assert backend.running_streams == 0 and not window.work_view.takes.is_recording()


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


def test_recording_two_takes_editing_them_and_exporting_the_one_that_stays(qtbot, window, backend, tmp_path):
    root = make_video_work(tmp_path / "obra", SECONDS, stage=[{"viewer": "piano", "part": ""}]).root
    window.open_work(root)
    view = window.work_view
    controller = view.controller
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(controller.is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: controller.clock.duration > SECONDS - 1, timeout=15000)
    view.sidebar.show_page("tracks")
    strip = view.takes_strip
    assert strip.isVisible() and strip.record_button.isEnabled() and not strip.rows

    # At another speed the take would be out of time: it explains why and, if cancelled, does not open the microphone.
    controller.set_speed_percent(80)
    assert strip.reason_label.isVisible() and "100 %" in strip.reason_label.text()
    answer_confirmation(QMessageBox.StandardButton.Cancel)
    click(strip.record_button)
    assert backend.running_streams == 0
    assert not view.takes.is_recording()
    controller.set_speed_percent(100)

    # Take 1, with the button; take 2, from the command palette and closed with the button.
    record_a_take(qtbot, window, backend)
    first = read_takes(view.paths)[0]
    assert first.name == "Take 1" and first.latency_ms == LATENCY_MS and first.sample_rate == 44_100
    assert (view.paths.takes_dir / first.file).is_file()
    controller.seek(2.0)
    run_from_palette(window, "record a take", PALETTE_LABEL)
    qtbot.waitUntil(lambda: view.takes.is_recording(), timeout=5000)
    play_into_microphone(qtbot, backend)
    click(strip.record_button)
    qtbot.waitUntil(lambda: len(strip.rows) == 2, timeout=10000)
    takes = read_takes(view.paths)
    assert [take.name for take in takes] == ["Take 1", "Take 2"]
    assert takes[1].start_seconds > takes[0].start_seconds + 1.0
    assert not controller.is_original_active()

    # Rename with the keyboard, mute, solo and volume: they reach the player and the disk; the right click resets them.
    row = strip.rows[takes[0].id]
    replace_text(row.name_edit, "Estribillo")
    QTest.keyClick(row.name_edit, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: read_takes(view.paths)[0].name == "Estribillo", timeout=5000)
    assert strip.rows[takes[0].id].name_edit.text() == "Estribillo"
    row = strip.rows[takes[0].id]
    click(row.mute_button)
    assert controller.mix_state().tracks[takes[0].term].is_muted
    right_click(row.mute_button)
    assert not row.mute_button.isChecked() and takes[0].term not in controller.mix_state().tracks
    click(row.solo_button)
    assert controller.mix_state().tracks[takes[0].term].is_soloed
    right_click(row.solo_button)
    assert not controller.mix_state().tracks
    drag_slider(row.volume.slider, 40)
    assert abs(controller.mix_state().tracks[takes[0].term].volume_percent - 40) <= 2
    right_click(row.volume.slider)
    assert row.volume.slider.value() == 100 and takes[0].term not in controller.mix_state().tracks
    assert set(controller.known_track_ids()) >= {take.term for take in takes}

    # Deleting asks for confirmation: "No" keeps it, "Yes" removes it from the list, from takes.json and from the disk.
    doomed = strip.rows[takes[1].id]
    answer_confirmation(QMessageBox.StandardButton.No)
    click(doomed.delete_button)
    assert len(strip.rows) == 2 and len(read_takes(view.paths)) == 2
    answer_confirmation(QMessageBox.StandardButton.Yes)
    click(doomed.delete_button)
    qtbot.waitUntil(lambda: len(strip.rows) == 1, timeout=5000)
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
    assert json.loads((view.paths.takes_file).read_text(encoding="utf-8"))["version"] == 1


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
    strip = view.takes_strip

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

    # Pan of the take: a click at the left end, the right click centers it, and left again.
    row = strip.rows[take.id]
    left_edge = QPoint(row.pan.MARGIN, row.pan.height() // 2)
    click(row.pan, left_edge)
    assert controller.mix_state().tracks[take.term].pan_percent == -100
    right_click(row.pan)
    assert row.pan.value() == 0 and take.term not in controller.mix_state().tracks
    click(row.pan, left_edge)
    assert controller.mix_state().tracks[take.term].pan_percent == -100
    for other in (takes[0], read_takes(view.paths)[2]):
        click(strip.rows[other.id].mute_button)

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
