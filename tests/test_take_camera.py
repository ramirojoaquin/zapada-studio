"""The camera of the takes: the list of Linux cameras, recording with ffmpeg and that the app never loads QtMultimedia
next to the FFmpeg of mpv."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

import pytest

from zapada.app.work.take_camera import (
    CameraDevice,
    FfmpegCameraBackend,
    build_record_command,
    list_video4linux_cameras,
)
from zapada.errors import CodedError


def test_lists_only_the_capture_nodes_of_the_video4linux_cameras(tmp_path):
    for folder, index, name in (("video0", "0", "Cam Link 4K"), ("video1", "1", "Cam Link 4K"),
                                ("video2", "0", "Webcam")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "index").write_text(index + "\n")
        (tmp_path / folder / "name").write_text(name + "\n")

    assert list_video4linux_cameras(tmp_path) == [CameraDevice("/dev/video0", "Cam Link 4K"),
                                                  CameraDevice("/dev/video2", "Webcam")]


def test_the_app_never_loads_qtmultimedia_next_to_the_ffmpeg_of_mpv():
    code = "import sys, zapada.app.main_window; sys.exit('PySide6.QtMultimedia' in sys.modules)"
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}

    assert subprocess.run([sys.executable, "-c", code], env=environment, check=False).returncode == 0


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")
def test_the_recording_command_closes_the_file_when_it_is_told_to_quit(tmp_path):
    """With `-nostdin` ffmpeg ignored the "q" and the video was left unclosed (the real camera showed it)."""
    path = tmp_path / "video.mp4"
    command = build_record_command(["-f", "lavfi", "-i", "testsrc=size=320x240:rate=15"], path)
    assert "-nostdin" not in command

    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(1.5)
    _output, error = process.communicate(b"q", timeout=10)

    assert process.returncode == 0, error
    seconds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                              str(path)],
                             capture_output=True, text=True, check=True).stdout
    assert float(seconds) > 0.5


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_backend_records_until_it_stops_and_reads_the_errors_of_a_failed_recording(tmp_path, caplog):
    backend = FfmpegCameraBackend()
    path = tmp_path / "video.mp4"
    backend._record(["-f", "lavfi", "-i", "testsrc=size=320x240:rate=15"], path)
    time.sleep(1.0)
    assert backend.stop() and path.stat().st_size > 0

    backend._record(["-f", "lavfi", "-i", "no-such-source"], tmp_path / "broken.mp4")
    assert not backend.stop()
    assert "No such filter: 'no-such-source'" in caplog.text


def test_starting_uses_the_cameras_already_listed(monkeypatch, tmp_path):
    backend = FfmpegCameraBackend()
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("zapada.app.work.take_camera.list_video4linux_cameras",
                        lambda: [CameraDevice("/dev/video0", "Webcam")])
    assert backend.devices() == [CameraDevice("/dev/video0", "Webcam")]
    monkeypatch.setattr("zapada.app.work.take_camera.list_video4linux_cameras",
                        lambda: pytest.fail("starting listed the cameras again"))
    recorded = []
    monkeypatch.setattr(backend, "_record", lambda arguments, path: recorded.append((arguments, path)))
    backend.start("/dev/video0", tmp_path / "video.mp4")
    assert recorded == [(["-f", "v4l2", "-i", "/dev/video0"], tmp_path / "video.mp4")]
    with pytest.raises(CodedError):
        backend.start("/dev/video9", tmp_path / "video.mp4")
