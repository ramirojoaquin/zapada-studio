"""Recording yourself playing (COMP-04): the session that joins the microphone, the player and the takes folder of the
open work. The mixer strip only shows and asks; here it records, saves aligned with the calibrated latency and tells."""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.player.controller import PlayerController
from zapada.app.tasks.error_messages import error_text
from zapada.app.work.take_camera import CameraBackend
from zapada.audio.audio_input import AudioInput
from zapada.audio.playback_limits import DEFAULT_SPEED_PERCENT
from zapada.audio.takes import CapturedVideo, Take, TakeRecorder, delete_take_files, remove_take, rename_take, save_take
from zapada.errors import CodedError, ErrorInfo
from zapada.separation.stems import read_manifest_or_none
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

PENDING_VIDEO_NAME = ".recording-video.mp4"
# The mixer process reads a take until it swaps in the sources without it, and Windows does not delete an open file:
# a deleted take's files are retried this often, this many times, before the error is shown.
DELETE_RETRY_MILLISECONDS = 250
DELETE_ATTEMPTS = 20


def is_at_take_speed(controller: PlayerController) -> bool:
    """A take is recorded with the work at 100 % and not transposed, so it stays in time with the work."""
    return controller.speed_percent == DEFAULT_SPEED_PERCENT and controller.pitch_shift_semitones == 0


class TakesSession(QObject):
    """One session per work view. `takes_changed` tells that the list changed; `recording_changed`, that a recording
    started or ended; `error_occurred` carries the text already translated."""

    takes_changed = Signal()
    recording_changed = Signal(bool)
    error_occurred = Signal(str)

    def __init__(self, controller: PlayerController, audio_input: AudioInput, latency_ms: Callable[[], float],
                 camera: CameraBackend | None = None, camera_id: Callable[[], str] = lambda: "",
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._latency_ms = latency_ms
        self.camera = camera
        self._camera_id = camera_id
        self._pending_video: CapturedVideo | None = None
        self._recorder = TakeRecorder(audio_input, controller.current_time)
        self._paths: WorkPaths | None = None

    def open_work(self, paths: WorkPaths) -> None:
        self._paths = paths

    def close_work(self) -> None:
        if self._recorder.is_recording:
            self._recorder.stop()
            self._discard_video()
            self.recording_changed.emit(False)
        self._paths = None

    def is_recording(self) -> bool:
        return self._recorder.is_recording

    def takes(self) -> list[Take]:
        return self.controller.takes()

    def toggle_recording(self) -> None:
        if self._recorder.is_recording:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self) -> None:
        """Opens the microphone and starts collecting; if the work was paused, it also plays it. Only at 100 % speed and
        not transposed, so the take stays in time with the work."""
        if self._paths is None or self._recorder.is_recording:
            return
        if not self.controller.is_mix_loaded():
            self._report(ErrorInfo("take-needs-mix"))
            return
        if not is_at_take_speed(self.controller):
            self._report(ErrorInfo("take-needs-normal-speed"))
            return
        try:
            self._recorder.start()
        except CodedError as error:
            logger.error("Could not open the microphone to record: %s", error.info)
            self._report(error.info)
            return
        if self.controller.is_paused():
            self.controller.toggle_pause()
        self._start_video()
        self.recording_changed.emit(True)

    def stop_recording(self) -> None:
        """Closes the microphone and saves what was captured as a new take (named "Take N")."""
        if not self._recorder.is_recording or self._paths is None:
            return
        capture = self._recorder.stop()
        video = self._finish_video()
        self.recording_changed.emit(False)
        paths = self._paths
        number = len(self.controller.takes()) + 1
        try:
            manifest_rate = self._work_sample_rate(paths)
            save_take(paths, self.tr("Take {number}").format(number=number), capture, self._latency_ms(),
                      manifest_rate, datetime.now(), video)
        except CodedError as error:
            logger.error("Could not save the take of %s: %s", paths.root, error.info)
            if video is not None:
                video.path.unlink(missing_ok=True)
            self._report(error.info)
            return
        self._reload()

    def _start_video(self) -> None:
        """With a chosen camera, records its video along with the take. If it does not open, the take goes on with the
        audio only."""
        camera_id = self._camera_id()
        if self.camera is None or not camera_id:
            return
        path = self._paths.takes_dir / PENDING_VIDEO_NAME
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.camera.start(camera_id, path)
        except (CodedError, OSError) as error:
            logger.error("Could not open the camera %s: %s", camera_id, error)
            self._report(error.info if isinstance(error, CodedError) else ErrorInfo("camera-unavailable"))
            return
        self._pending_video = CapturedVideo(path, self.controller.current_time())

    def _finish_video(self) -> CapturedVideo | None:
        video, self._pending_video = self._pending_video, None
        if video is None or self.camera is None:
            return None
        if not self.camera.stop():
            video.path.unlink(missing_ok=True)
            self._report(ErrorInfo("camera-failed"))
            return None
        return video

    def _discard_video(self) -> None:
        video = self._finish_video()
        if video is not None:
            video.path.unlink(missing_ok=True)

    def rename(self, take_id: str, name: str) -> None:
        name = name.strip()
        if self._paths is None or not name:
            self.takes_changed.emit()
            return
        self._edit(lambda paths: rename_take(paths, take_id, name))

    def delete(self, take_id: str) -> None:
        """Removes the take from the list and the mixer first, and then deletes its files."""
        paths = self._paths
        if paths is None:
            return
        try:
            doomed, _remaining = remove_take(paths, take_id)
        except CodedError as error:
            logger.error("Could not delete the take %s in %s: %s", take_id, paths.root, error.info)
            self._report(error.info)
            self._reload()
            return
        self._reload()
        self._delete_files(paths, doomed, DELETE_ATTEMPTS)

    def _delete_files(self, paths: WorkPaths, take: Take, attempts_left: int) -> None:
        try:
            delete_take_files(paths, take)
        except CodedError as error:
            if attempts_left > 1:
                QTimer.singleShot(DELETE_RETRY_MILLISECONDS, self,
                                  lambda: self._delete_files(paths, take, attempts_left - 1))
                return
            logger.error("Could not delete the files of the take %s in %s: %s", take.id, paths.root, error.info)
            self._report(error.info)

    def _edit(self, change: Callable[[WorkPaths], object]) -> None:
        try:
            change(self._paths)
        except CodedError as error:
            logger.error("Could not change the take in %s: %s", self._paths.root, error.info)
            self._report(error.info)
        self._reload()

    def _reload(self) -> None:
        self.controller.reload_takes()
        self.takes_changed.emit()

    def _work_sample_rate(self, paths: WorkPaths) -> int:
        manifest = read_manifest_or_none(paths.stems_manifest_file)
        if manifest is None:
            raise CodedError("take-needs-mix")
        return manifest.sample_rate

    def _report(self, info: ErrorInfo) -> None:
        self.error_occurred.emit(error_text(info))
