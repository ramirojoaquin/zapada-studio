"""The camera of the takes: the list of cameras and recording their video to a file while a take records.
`CameraBackend` is what the takes session uses; `FfmpegCameraBackend` does it with an ffmpeg process and the tests put a
fake camera (tests/fake_camera.py): none opens a real camera. QtMultimedia is avoided on purpose: it brings its own
FFmpeg and, loaded next to the one of mpv in the same process, the symbols of the 2 versions clash and the app
crashes."""
from __future__ import annotations

import logging
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Protocol

from zapada.errors import CodedError
from zapada.runtime.processes import hidden_window_options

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
        """The cameras connected now."""

    def start(self, device_id: str, path: Path) -> None:
        """Starts recording the video of the camera into `path`. Raises `camera-unavailable` if it does not open."""

    def stop(self) -> bool:
        """Ends the recording and leaves the file closed. Returns whether a video was left."""


def list_video4linux_cameras(folder: Path = VIDEO_DEVICES_FOLDER) -> list[CameraDevice]:
    """The cameras of Linux: the capture node (`index` 0) of each /sys/class/video4linux/videoN."""
    cameras = []
    for entry in sorted(folder.glob("video*"), key=lambda found: int(found.name[5:] or 0)):
        try:
            if (entry / "index").read_text().strip() != "0":
                continue
            name = (entry / "name").read_text().strip()
        except OSError as error:
            logger.warning("Could not read the camera %s: %s", entry, error)
            continue
        cameras.append(CameraDevice(f"/dev/{entry.name}", name))
    return cameras


def list_avfoundation_cameras() -> list[CameraDevice]:
    """The cameras of macOS, from the video list ffmpeg prints."""
    try:
        listing = subprocess.run(["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                                 capture_output=True, text=True, timeout=LIST_TIMEOUT_SECONDS, check=False,
                                 **hidden_window_options()).stderr
    except (OSError, subprocess.TimeoutExpired) as error:
        logger.warning("Could not list the cameras: %s", error)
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
    """The ffmpeg that records `input_arguments` into `path`. Without `-nostdin`: ffmpeg ends when it reads "q" on its
    standard input and that option ignores it, so the recording would not close the file and the process got killed."""
    return ["ffmpeg", "-hide_banner", "-v", "error", "-y", *input_arguments, "-an", "-c:v", "libx264",
            "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p", str(path)]


class FfmpegCameraBackend:
    """One camera at a time, with an ffmpeg that writes the video to disk until it is asked to stop."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._path: Path | None = None
        self._errors: IO[bytes] | None = None
        # The cameras of the last listing: the strip lists them when the work opens, so starting does not list again
        # (on macOS that runs another ffmpeg).
        self._devices: list[CameraDevice] | None = None

    def devices(self) -> list[CameraDevice]:
        if sys.platform == "darwin":
            self._devices = list_avfoundation_cameras()
        elif sys.platform.startswith("linux"):
            self._devices = list_video4linux_cameras()
        else:
            self._devices = []
        return self._devices

    def start(self, device_id: str, path: Path) -> None:
        devices = self._devices if self._devices is not None else self.devices()
        if device_id not in {camera.id for camera in devices}:
            raise CodedError("camera-unavailable", device_id)
        input_format = "avfoundation" if sys.platform == "darwin" else "v4l2"
        try:
            self._record(["-f", input_format, "-i", device_id], path)
        except OSError as error:
            raise CodedError("camera-unavailable", f"{device_id}: {error}") from error

    def _record(self, input_arguments: list[str], path: Path) -> None:
        """Starts the ffmpeg that records into `path`. Its errors go to a temporary file instead of a pipe nobody reads
        while it records: a full pipe would block ffmpeg and cut the take."""
        errors = tempfile.TemporaryFile()  # noqa: SIM115 (it lives as long as the recording; `stop` closes it)
        try:
            self._process = subprocess.Popen(build_record_command(input_arguments, path), stdin=subprocess.PIPE,
                                             stderr=errors, **hidden_window_options())
        except OSError:
            errors.close()
            raise
        self._path, self._errors = path, errors

    def stop(self) -> bool:
        process, path, errors = self._process, self._path, self._errors
        self._process = self._path = self._errors = None
        if process is None or path is None or errors is None:
            return False
        with errors:
            try:
                process.communicate(b"q", timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                logger.error("The camera did not stop in time while recording %s", path)
                return False
            if process.returncode != 0:
                errors.seek(0)
                logger.error("The camera failed while recording %s: %s", path,
                             errors.read().decode(errors="replace").strip())
                return False
        return path.is_file() and path.stat().st_size > 0
