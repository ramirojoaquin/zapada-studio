"""La cámara de las tomas: la lista de cámaras de Linux y que la app no cargue QtMultimedia junto al FFmpeg de mpv."""
from __future__ import annotations

import os
import subprocess
import sys

from zapada.app.work.take_camera import CameraDevice, list_video4linux_cameras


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
