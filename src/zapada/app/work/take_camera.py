"""La cámara de las tomas (COMP-04): la lista de cámaras y grabar su video a un archivo mientras se graba una toma.
`CameraBackend` es lo que usa la sesión de tomas; `QtCameraBackend` lo hace con QtMultimedia (LGPL-3.0, parte de
PySide6) y las pruebas ponen una cámara falsa (tests/fake_camera.py): ninguna abre una cámara real."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QMediaRecorder

from zapada.errors import CodedError

logger = logging.getLogger(__name__)

STOP_TIMEOUT_MS = 5000


@dataclass(frozen=True)
class CameraDevice:
    id: str
    name: str


class CameraBackend(Protocol):
    def devices(self) -> list[CameraDevice]:
        """Las cámaras conectadas ahora."""

    def start(self, device_id: str, path: Path) -> None:
        """Empieza a grabar el video de la cámara en `path`. Lanza `camera-unavailable` si no abre."""

    def stop(self) -> bool:
        """Termina la grabación y deja el archivo cerrado. Devuelve si quedó un video."""


class QtCameraBackend:
    """Una cámara por vez, con QMediaCaptureSession: cámara y grabador se crean al empezar y se sueltan al parar."""

    def __init__(self) -> None:
        self._camera: QCamera | None = None
        self._session: QMediaCaptureSession | None = None
        self._recorder: QMediaRecorder | None = None
        self._path: Path | None = None
        self._failure = ""

    def devices(self) -> list[CameraDevice]:
        return [CameraDevice(bytes(device.id()).decode(), device.description()) for device in QMediaDevices.videoInputs()]

    def start(self, device_id: str, path: Path) -> None:
        device = next((found for found in QMediaDevices.videoInputs() if bytes(found.id()).decode() == device_id), None)
        if device is None:
            raise CodedError("camera-unavailable", device_id)
        self._failure = ""
        self._path = path
        self._camera = QCamera(device)
        self._session = QMediaCaptureSession()
        self._recorder = QMediaRecorder()
        self._session.setCamera(self._camera)
        self._session.setRecorder(self._recorder)
        self._recorder.setOutputLocation(QUrl.fromLocalFile(str(path)))
        self._recorder.errorOccurred.connect(self._on_error)
        self._camera.errorOccurred.connect(self._on_error)
        self._camera.start()
        self._recorder.record()

    def stop(self) -> bool:
        recorder, camera, path = self._recorder, self._camera, self._path
        if recorder is None or camera is None or path is None:
            return False
        loop = QEventLoop()
        recorder.recorderStateChanged.connect(
            lambda state: loop.quit() if state == QMediaRecorder.RecorderState.StoppedState else None)
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        recorder.stop()
        if recorder.recorderState() != QMediaRecorder.RecorderState.StoppedState:
            timer.start(STOP_TIMEOUT_MS)
            loop.exec()
        camera.stop()
        self._camera = self._session = self._recorder = self._path = None
        if self._failure:
            logger.error("La cámara falló al grabar %s: %s", path, self._failure)
            return False
        return path.is_file() and path.stat().st_size > 0

    def _on_error(self, *arguments: object) -> None:
        self._failure = " ".join(str(argument) for argument in arguments[1:] or arguments)
