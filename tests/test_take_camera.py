"""La cámara de las tomas: la lista de cámaras de Linux y que la app no cargue QtMultimedia junto al FFmpeg de mpv."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

import pytest

from zapada.app.work.take_camera import CameraDevice, build_record_command, list_video4linux_cameras


def test_lists_only_the_capture_nodes_of_the_video4linux_cameras(tmp_path):
    for folder, index, name in (("video0", "0", "Cam Link 4K"), ("video1", "1", "Cam Link 4K"), ("video2", "0", "Webcam")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "index").write_text(index + "\n")
        (tmp_path / folder / "name").write_text(name + "\n")

    assert list_video4linux_cameras(tmp_path) == [CameraDevice("/dev/video0", "Cam Link 4K"),
                                                  CameraDevice("/dev/video2", "Webcam")]


def test_the_app_never_loads_qtmultimedia_next_to_the_ffmpeg_of_mpv():
    code = "import sys, zapada.app.main_window; sys.exit('PySide6.QtMultimedia' in sys.modules)"
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}

    assert subprocess.run([sys.executable, "-c", code], env=environment, check=False).returncode == 0


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="necesita ffmpeg")
def test_the_recording_command_closes_the_file_when_it_is_told_to_quit(tmp_path):
    """Regresión: con `-nostdin` ffmpeg ignoraba la "q" y el video quedaba sin cerrar (la cámara real lo mostró)."""
    path = tmp_path / "video.mp4"
    command = build_record_command(["-f", "lavfi", "-i", "testsrc=size=320x240:rate=15"], path)
    assert "-nostdin" not in command

    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(1.5)
    _output, error = process.communicate(b"q", timeout=10)

    assert process.returncode == 0, error
    seconds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, check=True).stdout
    assert float(seconds) > 0.5
