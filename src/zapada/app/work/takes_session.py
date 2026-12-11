"""Recording yourself playing: the session that joins the microphone, the player and the recorded tracks of the open
work. The lanes, the mixer and the Tracks panel only show and ask; here it arms a track (and shows the input level),
records into it, saves aligned with the calibrated latency as a new version and tells where it went."""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.player.controller import PlayerController
from zapada.app.tasks.error_messages import error_text
from zapada.app.work.take_camera import CameraBackend
from zapada.audio.audio_input import AudioInput
from zapada.audio.playback_limits import DEFAULT_SPEED_PERCENT
from zapada.audio.takes import (
    CapturedVideo,
    InputLevelMeter,
    RecordedTrack,
    Take,
    TakeRecorder,
    TakesDocument,
    create_track,
    delete_take_files,
    remove_take,
    remove_track,
    save_take,
    take_path,
    update_track,
)
from zapada.errors import CodedError, ErrorInfo
from zapada.separation.stems import read_manifest_or_none
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

PENDING_VIDEO_NAME = ".recording-video.mp4"
# The mixer process reads a take until it swaps in the sources without it, and Windows does not delete an open file:
# a deleted take's files are retried this often, this many times, before the error is shown.
DELETE_RETRY_MILLISECONDS = 250
DELETE_ATTEMPTS = 20
# How often the input level of the armed track is shown (about 30 times per second, like the mixer meters).
LEVEL_INTERVAL_MILLISECONDS = 33


def is_at_take_speed(controller: PlayerController) -> bool:
    """A take is recorded with the work at 100 % and not transposed, so it stays in time with the work."""
    return controller.speed_percent == DEFAULT_SPEED_PERCENT and controller.pitch_shift_semitones == 0


class TakesSession(QObject):
    """One session per work view. `takes_changed` tells that the tracks or their takes changed; `recording_changed`,
    that a recording started or ended; `armed_changed`, which track is armed (its mixer name, empty if none);
    `input_level_changed`, the input peak (0 to 1) while a track is armed; `take_saved`, the track's name and the file
    of a new take; `error_occurred` carries the text already translated."""

    takes_changed = Signal()
    recording_changed = Signal(bool)
    armed_changed = Signal(str)
    input_level_changed = Signal(float)
    take_saved = Signal(str, str)
    error_occurred = Signal(str)

    def __init__(self, controller: PlayerController, audio_input: AudioInput, latency_ms: Callable[[], float],
                 camera: CameraBackend | None = None, camera_id: Callable[[], str] = lambda: "",
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.audio_input = audio_input
        self._latency_ms = latency_ms
        self.camera = camera
        self._camera_id = camera_id
        self._pending_video: CapturedVideo | None = None
        self._recorder = TakeRecorder(audio_input, controller.current_time)
        self._meter = InputLevelMeter(audio_input)
        self._level_timer = QTimer(self)
        self._level_timer.setInterval(LEVEL_INTERVAL_MILLISECONDS)
        self._level_timer.timeout.connect(lambda: self.input_level_changed.emit(self._meter.take_peak()))
        self._armed_track = ""
        self._paths: WorkPaths | None = None

    def open_work(self, paths: WorkPaths) -> None:
        self._paths = paths

    def close_work(self) -> None:
        if self._recorder.is_recording:
            self._recorder.stop()
            self._discard_video()
            self.recording_changed.emit(False)
        self._disarm()
        self._paths = None

    def is_recording(self) -> bool:
        return self._recorder.is_recording

    def takes(self) -> TakesDocument:
        return self.controller.takes()

    @property
    def armed_track(self) -> str:
        """The id of the armed track (where Record goes), empty if none."""
        return self._armed_track

    def armed_term(self) -> str:
        track = self.takes().track(self._armed_track)
        return "" if track is None else track.term

    def recorded_peaks(self) -> tuple[float, float, np.ndarray]:
        """What is being recorded, for the lane's waveform (see TakeRecorder.recorded_peaks)."""
        return self._recorder.recorded_peaks()

    def sounding_file(self, track_id: str) -> Path | None:
        """The file of the take that sounds of a track, if it has one."""
        document = self.takes()
        track = document.track(track_id)
        take = document.active_take(track) if track is not None else None
        return None if take is None or self._paths is None else take_path(self._paths, take)

    def add_track(self, name: str, instrument: str) -> RecordedTrack | None:
        """Adds an empty recorded track and arms it."""
        if self._paths is None:
            return None
        try:
            track = create_track(self._paths, name.strip() or self.default_track_name(), instrument, datetime.now())
        except CodedError as error:
            logger.error("Could not add a recorded track in %s: %s", self._paths.root, error.info)
            self._report(error.info)
            return None
        self._reload()
        self.arm(track.id)
        return track

    def default_track_name(self) -> str:
        return self.tr("My take {number}").format(number=len(self.takes().tracks) + 1)

    def toggle_arm(self, track_id: str) -> None:
        if self._armed_track == track_id:
            if not self._recorder.is_recording:
                self._disarm()
        else:
            self.arm(track_id)

    def arm(self, track_id: str) -> None:
        """Arms a track: Record goes into it and its lane shows the input level. Not while recording another one."""
        if self._recorder.is_recording or self._armed_track == track_id:
            return
        try:
            self._meter.start()
        except CodedError as error:
            logger.error("Could not open the microphone to arm a track: %s", error.info)
            self._report(error.info)
            return
        self._armed_track = track_id
        self._level_timer.start()
        self.armed_changed.emit(self.armed_term())

    def _disarm(self) -> None:
        if not self._armed_track:
            return
        self._armed_track = ""
        self._level_timer.stop()
        self._meter.stop()
        self.armed_changed.emit("")

    def toggle_recording(self) -> None:
        if self._recorder.is_recording:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self) -> None:
        """Records into the armed track (without one, it adds "My take N" with the Play along instrument and arms it);
        if the work was paused, it also plays it. Only at 100 % speed and not transposed, so the take stays in time
        with the work."""
        if self._paths is None or self._recorder.is_recording:
            return
        if not self.controller.is_mix_loaded():
            self._report(ErrorInfo("take-needs-mix"))
            return
        if not is_at_take_speed(self.controller):
            self._report(ErrorInfo("take-needs-normal-speed"))
            return
        if self.takes().track(self._armed_track) is None:
            self._disarm()
            instrument = self.controller.mix_state().your_part.instrument or ""
            if self.add_track(self.default_track_name(), instrument) is None or not self._armed_track:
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
        """Closes the recording and saves what was captured as a new take of the armed track ("Take N"), the one that
        sounds; the track stays armed."""
        if not self._recorder.is_recording or self._paths is None:
            return
        capture = self._recorder.stop()
        video = self._finish_video()
        self.recording_changed.emit(False)
        paths, track = self._paths, self.takes().track(self._armed_track)
        if track is None:
            self._report(ErrorInfo("recorded-track-not-found"))
            return
        number = len(self.takes().takes_of(track.id)) + 1
        try:
            take = save_take(paths, track.id, self.tr("Take {number}").format(number=number), capture,
                             self._latency_ms(), self._work_sample_rate(paths), datetime.now(), video)
        except CodedError as error:
            logger.error("Could not save the take of %s: %s", paths.root, error.info)
            if video is not None:
                video.path.unlink(missing_ok=True)
            self._report(error.info)
            return
        self._reload()
        self.take_saved.emit(track.name, str(take_path(paths, take)))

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

    def rename_track(self, track_id: str, name: str) -> None:
        name = name.strip()
        if self._paths is None or not name:
            self.takes_changed.emit()
            return
        self._edit(lambda paths: update_track(paths, track_id, name=name))

    def set_instrument(self, track_id: str, instrument: str) -> None:
        """The instrument the track is transcribed with (its notes stay until it is transcribed again)."""
        if self._paths is not None:
            self._edit(lambda paths: update_track(paths, track_id, instrument=instrument))

    def choose_take(self, track_id: str, take_id: str) -> None:
        """Which version of the track sounds."""
        if self._paths is not None:
            self._edit(lambda paths: update_track(paths, track_id, active_take=take_id))

    def delete_take(self, take_id: str) -> None:
        """Removes a version from its track and the mixer first, and then deletes its files."""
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

    def remove_track(self, track_id: str) -> None:
        """Removes a track with all its versions (disarming it if it was armed), then deletes their files."""
        paths = self._paths
        if paths is None or (self._recorder.is_recording and track_id == self._armed_track):
            return
        try:
            doomed, _remaining = remove_track(paths, track_id)
        except CodedError as error:
            logger.error("Could not remove the recorded track %s in %s: %s", track_id, paths.root, error.info)
            self._report(error.info)
            self._reload()
            return
        if track_id == self._armed_track:
            self._disarm()
        self._reload()
        for take in doomed:
            self._delete_files(paths, take, DELETE_ATTEMPTS)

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
