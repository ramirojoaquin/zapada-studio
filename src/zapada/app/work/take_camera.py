"""La cámara de las tomas (COMP-04): la lista de cámaras y grabar su video a un archivo mientras se graba una toma.
`CameraBackend` es lo que usa la sesión de tomas; `FfmpegCameraBackend` lo hace con un proceso de ffmpeg y las pruebas
ponen una cámara falsa (tests/fake_camera.py): ninguna abre una cámara real. No se usa QtMultimedia a propósito: trae su
propio FFmpeg y, cargado junto al de mpv en el mismo proceso, los símbolos de las 2 versiones se pisan y la app se cae."""
from __future__ import annotations

import logging
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from zapada.errors import CodedError

logger = logging.getLogger(__name__)

STOP_TIMEOUT_SECONDS = 5
LIST_TIMEOUT_SECONDS = 5
VIDEO_DEVICES_FOLDER = Path("/sys/class/video4linux")
AVFOUNDATION_DEVICE = re.compile(r"\[(\d+)\] (.+)$")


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


def list_video4linux_cameras(folder: Path = VIDEO_DEVICES_FOLDER) -> list[CameraDevice]:
    """Las cámaras de Linux: el nodo de captura (`index` 0) de cada /sys/class/video4linux/videoN."""
    cameras = []
    for entry in sorted(folder.glob("video*"), key=lambda found: int(found.name[5:] or 0)):
        try:
            if (entry / "index").read_text().strip() != "0":
                continue
            name = (entry / "name").read_text().strip()
        except OSError as error:
            logger.warning("No se pudo leer la cámara %s: %s", entry, error)
            continue
        cameras.append(CameraDevice(f"/dev/{entry.name}", name))
    return cameras


def list_avfoundation_cameras() -> list[CameraDevice]:
    """Las cámaras de macOS, de la lista de video que imprime ffmpeg."""
    try:
        listing = subprocess.run(["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                                 capture_output=True, text=True, timeout=LIST_TIMEOUT_SECONDS, check=False).stderr
    except (OSError, subprocess.TimeoutExpired) as error:
        logger.warning("No se pudo listar las cámaras: %s", error)
        return []
    cameras = []
    for line in listing.splitlines():
        if "audio devices" in line:
            break
        found = AVFOUNDATION_DEVICE.search(line)
        if found and "video devices" not in line:
            cameras.append(CameraDevice(found.group(1), found.group(2).strip()))
    return cameras


def build_record_command(input_arguments: list[str], path: Path) -> list[str]:
    """El ffmpeg que graba `input_arguments` en `path`. Sin `-nostdin`: ffmpeg termina al leer "q" por su entrada
    estándar y con esa opción la ignora, así que la grabación no cerraba el archivo y se terminaba matando el proceso."""
    return ["ffmpeg", "-hide_banner", "-v", "error", "-y", *input_arguments, "-an", "-c:v", "libx264",
            "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p", str(path)]


class FfmpegCameraBackend:
    """Una cámara por vez, con un ffmpeg que escribe el video a disco hasta que se le pide terminar."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._path: Path | None = None

    def devices(self) -> list[CameraDevice]:
        if sys.platform == "darwin":
            return list_avfoundation_cameras()
        if sys.platform.startswith("linux"):
            return list_video4linux_cameras()
        return []

    def start(self, device_id: str, path: Path) -> None:
        if device_id not in {camera.id for camera in self.devices()}:
            raise CodedError("camera-unavailable", device_id)
        input_format = "avfoundation" if sys.platform == "darwin" else "v4l2"
        command = build_record_command(["-f", input_format, "-i", device_id], path)
        try:
            self._process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as error:
            raise CodedError("camera-unavailable", f"{device_id}: {error}") from error
        self._path = path

    def stop(self) -> bool:
        process, path = self._process, self._path
        self._process = self._path = None
        if process is None or path is None:
            return False
        try:
            stderr = process.communicate(b"q", timeout=STOP_TIMEOUT_SECONDS)[1]
        except subprocess.TimeoutExpired:
            process.kill()
            stderr = process.communicate()[1]
            logger.error("La cámara no terminó a tiempo al grabar %s", path)
            return False
        if process.returncode != 0:
            logger.error("La cámara falló al grabar %s: %s", path, stderr.decode(errors="replace").strip())
            return False
        return path.is_file() and path.stat().st_size > 0
