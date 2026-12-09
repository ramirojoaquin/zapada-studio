"""Cámara falsa para las pruebas: nunca abre una cámara real. Al parar escribe con ffmpeg un video de color liso con el
largo del tiempo que estuvo grabando."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

from zapada.app.work.take_camera import CameraDevice
from zapada.errors import CodedError

FAKE_CAMERA = CameraDevice("fake-camera", "Fake camera")
FAKE_COLOR = "0x00ff00"


class FakeCameraBackend:
    def __init__(self, is_broken: bool = False) -> None:
        self.is_broken = is_broken
        self.started: list[str] = []
        self._path: Path | None = None
        self._began = 0.0

    def devices(self) -> list[CameraDevice]:
        return [FAKE_CAMERA]

    def start(self, device_id: str, path: Path) -> None:
        if self.is_broken:
            raise CodedError("camera-unavailable", device_id)
        self.started.append(device_id)
        self._path, self._began = path, time.monotonic()

    def stop(self) -> bool:
        path, self._path = self._path, None
        if path is None:
            return False
        seconds = max(0.5, time.monotonic() - self._began)
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
             f"color=c={FAKE_COLOR}:s=320x240:r=15:d={seconds:.3f}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
             str(path)], capture_output=True, check=False)
        return result.returncode == 0
