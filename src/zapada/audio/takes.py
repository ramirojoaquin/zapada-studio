"""Takes (COMP-04): what the user records with the microphone while the work plays. Without Qt.

`TakeRecorder` gathers the audio input's blocks and, for each one, the work position playback was at. `align_capture`
subtracts the calibrated latency (COMP-06) and brings the take to the work's timeline, and `save_take` saves it as a
mono FLAC with the silence in front, so the mixer reads it like any other track (same frame zero as the work).
`takes.json` lists the takes (docs/formats.md, "takes.json").
"""
from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from statistics import median

import numpy as np

from zapada.audio.audio_input import AudioInput
from zapada.audio.latency_calibration import MILLISECONDS
from zapada.errors import CodedError
from zapada.files import atomic_destination, write_json_atomically
from zapada.works.work import WorkPaths

FORMAT_VERSION = 1
TAKE_PREFIX = "take-"
TAKE_SUBTYPE = "PCM_16"
TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S"


class TakesError(CodedError):
    """takes.json or a take could not be read or written."""


@dataclass(frozen=True)
class Take:
    """A take: `file` is relative to the takes folder and `start_seconds` says where the sound starts in the work (the
    file already carries that silence in front)."""

    id: str
    name: str
    file: str
    created_at: str
    start_seconds: float
    duration_seconds: float
    latency_ms: float
    sample_rate: int
    # The camera video (optional): file relative to the takes folder and the work second where it starts.
    video_file: str = ""
    video_start_seconds: float = 0.0

    @property
    def has_video(self) -> bool:
        return bool(self.video_file)

    @property
    def term(self) -> str:
        """The name the take enters the mixer with (key of its M, S and volume)."""
        return take_term(self.id)


@dataclass(frozen=True)
class CapturedTake:
    """What was captured, unaligned: the mono samples and the work position where the first one fell."""

    samples: np.ndarray
    sample_rate: int
    start_seconds: float


@dataclass(frozen=True)
class CapturedVideo:
    """A take's recorded video: the temporary file and the work position where it was asked to start."""

    path: Path
    position_seconds: float


def take_term(take_id: str) -> str:
    return TAKE_PREFIX + take_id


def take_path(paths: WorkPaths, take: Take) -> Path:
    return paths.takes_dir / take.file


def take_video_path(paths: WorkPaths, take: Take) -> Path:
    return paths.takes_dir / take.video_file


def take_videos(paths: WorkPaths, takes: list[Take]) -> dict[str, Path]:
    """Video of each take that has one and is on disk, by its name in the mixer."""
    return {take.term: take_video_path(paths, take) for take in takes
            if take.has_video and take_video_path(paths, take).is_file()}


def take_sources(paths: WorkPaths, takes: list[Take]) -> dict[str, Path]:
    """File of each take that is on disk, by its name in the mixer."""
    return {take.term: take_path(paths, take) for take in takes if take_path(paths, take).is_file()}


def new_take_id(created: datetime, takes: list[Take]) -> str:
    """Id with the recording's date and time; if one already exists (2 takes in the same second) it adds a number."""
    base = created.strftime(TIMESTAMP_FORMAT)
    taken = {take.id for take in takes}
    candidate, number = base, 1
    while candidate in taken:
        number += 1
        candidate = f"{base}-{number}"
    return candidate


def estimate_start_seconds(offsets: list[float]) -> float:
    """Work position where the first sample fell, as the median of what each block gave: playback reaches each block
    with its own delay and the median discards it."""
    return median(offsets) if offsets else 0.0


def align_capture(capture: CapturedTake, latency_seconds: float) -> tuple[np.ndarray, float]:
    """Brings the capture to the work's timeline. What the musician plays at work second t comes back through the
    microphone at t plus the latency (the round trip one the calibration measures), so those samples at the start are
    discarded. Returns the samples and the work second where they start (never negative)."""
    drop = max(0, round(latency_seconds * capture.sample_rate))
    samples = capture.samples[drop:]
    start = capture.start_seconds
    if start < 0.0:
        samples = samples[round(-start * capture.sample_rate):]
        start = 0.0
    return samples, start


def align_video_start(position_seconds: float, latency_seconds: float) -> float:
    """The work second where the camera video starts. Like the audio, what the person does in time with work second t
    reaches the image at t plus the capture latency: the video is shifted forward in the work by that latency so its
    image and its sound end up in time. It can come out negative (the export trims it)."""
    return position_seconds - max(0.0, latency_seconds)


def resample_mono(samples: np.ndarray, sample_rate: int, target_rate: int) -> np.ndarray:
    if sample_rate == target_rate or len(samples) == 0:
        return samples
    import soxr

    return soxr.resample(samples, sample_rate, target_rate, quality="HQ").astype(np.float32)


def read_takes(paths: WorkPaths) -> list[Take]:
    """Reads takes.json; if it does not exist, there are no takes."""
    path = paths.takes_file
    if not path.is_file():
        return []
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if document["version"] != FORMAT_VERSION:
            raise TakesError("takes-version-unsupported", str(document["version"]), path=str(path))
        return [Take(str(entry["id"]), str(entry["name"]), str(entry["file"]), str(entry["created_at"]),
                     float(entry["start_seconds"]), float(entry["duration_seconds"]), float(entry["latency_ms"]),
                     int(entry["sample_rate"]), str(entry.get("video_file", "")),
                     float(entry.get("video_start_seconds", 0.0))) for entry in document["takes"]]
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise TakesError("takes-unreadable", str(error), path=str(path)) from error


def write_takes(paths: WorkPaths, takes: list[Take]) -> None:
    """Atomic write: a temporary file in the same folder and a rename."""
    path = paths.takes_file
    document = {"version": FORMAT_VERSION, "takes": [
        {"id": take.id, "name": take.name, "file": take.file, "created_at": take.created_at,
         "start_seconds": round(take.start_seconds, 4), "duration_seconds": round(take.duration_seconds, 4),
         "latency_ms": round(take.latency_ms, 2), "sample_rate": take.sample_rate,
         **({"video_file": take.video_file, "video_start_seconds": round(take.video_start_seconds, 4)}
            if take.has_video else {})} for take in takes]}
    try:
        write_json_atomically(path, document)
    except OSError as error:
        raise TakesError("takes-unsaveable", str(error), path=str(path)) from error


def save_take(paths: WorkPaths, name: str, capture: CapturedTake, latency_ms: float, work_sample_rate: int,
              created: datetime, video: CapturedVideo | None = None) -> Take:
    """Aligns the capture, brings it to the mix's rate, writes it with the silence in front and adds it to takes.json.
    With `video`, it moves it next to the audio (same id) and saves its start aligned with the latency. Raises
    `take-empty` if nothing was left to save."""
    import soundfile

    samples, start_seconds = align_capture(capture, latency_ms / MILLISECONDS)
    samples = resample_mono(samples, capture.sample_rate, work_sample_rate)
    if len(samples) == 0:
        raise TakesError("take-empty", "no samples after the latency")
    takes = read_takes(paths)
    take_id = new_take_id(created, takes)
    file_name = f"{take_id}.flac"
    lead_frames = round(start_seconds * work_sample_rate)
    path = paths.takes_dir / file_name
    try:
        with (atomic_destination(path) as temporary,
              soundfile.SoundFile(str(temporary), "w", work_sample_rate, 1, TAKE_SUBTYPE, format="FLAC") as target):
            target.write(np.zeros(lead_frames, dtype=np.float32))
            target.write(np.clip(samples, -1.0, 1.0))
    except (OSError, RuntimeError) as error:
        raise TakesError("takes-unsaveable", str(error), path=str(path)) from error
    video_file, video_start = "", 0.0
    if video is not None:
        video_file = f"{take_id}{video.path.suffix}"
        video_start = align_video_start(video.position_seconds, latency_ms / MILLISECONDS)
        try:
            video.path.replace(paths.takes_dir / video_file)
        except OSError as error:
            raise TakesError("takes-unsaveable", str(error), path=str(paths.takes_dir / video_file)) from error
    take = Take(take_id, name, file_name, created.isoformat(timespec="seconds"), start_seconds,
                len(samples) / work_sample_rate, latency_ms, work_sample_rate, video_file, video_start)
    write_takes(paths, [*takes, take])
    return take


def rename_take(paths: WorkPaths, take_id: str, name: str) -> list[Take]:
    takes = read_takes(paths)
    if not any(take.id == take_id for take in takes):
        raise TakesError("take-not-found", take_id)
    renamed = [replace(take, name=name) if take.id == take_id else take for take in takes]
    write_takes(paths, renamed)
    return renamed


def delete_take(paths: WorkPaths, take_id: str) -> list[Take]:
    """Removes the take from takes.json and deletes its file."""
    doomed, remaining = remove_take(paths, take_id)
    delete_take_files(paths, doomed)
    return remaining


def remove_take(paths: WorkPaths, take_id: str) -> tuple[Take, list[Take]]:
    """Removes the take from takes.json and leaves its files: the removed take and the ones that remain."""
    takes = read_takes(paths)
    doomed = next((take for take in takes if take.id == take_id), None)
    if doomed is None:
        raise TakesError("take-not-found", take_id)
    remaining = [take for take in takes if take.id != take_id]
    write_takes(paths, remaining)
    return doomed, remaining


def delete_take_files(paths: WorkPaths, take: Take) -> None:
    """Deletes the audio and the video of a take already removed from takes.json."""
    try:
        take_path(paths, take).unlink(missing_ok=True)
        if take.has_video:
            take_video_path(paths, take).unlink(missing_ok=True)
    except OSError as error:
        raise TakesError("takes-unsaveable", str(error), path=str(take_path(paths, take))) from error


class TakeRecorder:
    """Records the audio input while the work plays. The blocks arrive from the audio thread; `work_position` returns
    the work position at that instant (the playback clock)."""

    def __init__(self, audio_input: AudioInput, work_position: Callable[[], float]) -> None:
        self.audio_input = audio_input
        self._work_position = work_position
        self._lock = threading.Lock()
        self._blocks: list[np.ndarray] = []
        self._offsets: list[float] = []
        self._frames = 0
        self._sample_rate = 0
        self._is_recording = False

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    def start(self) -> None:
        """Opens the microphone and starts gathering. If it does not open, it raises the input's CodedError."""
        with self._lock:
            self._blocks, self._offsets, self._frames = [], [], 0
        self.audio_input.subscribe(self._on_block)
        self._is_recording = True

    def stop(self) -> CapturedTake:
        """Closes the microphone and hands over what was captured."""
        self._is_recording = False
        self.audio_input.unsubscribe(self._on_block)
        with self._lock:
            samples = np.concatenate(self._blocks) if self._blocks else np.zeros(0, dtype=np.float32)
            capture = CapturedTake(samples, self._sample_rate, estimate_start_seconds(self._offsets))
            self._blocks, self._offsets = [], []
        return capture

    def _on_block(self, block: np.ndarray, sample_rate: int) -> None:
        position = self._work_position()
        with self._lock:
            self._blocks.append(block.copy())
            self._frames += len(block)
            self._sample_rate = sample_rate
            self._offsets.append(position - self._frames / sample_rate)
