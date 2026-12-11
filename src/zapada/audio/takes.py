"""Takes: what the user records with the microphone while the work plays. Without Qt.

The person adds recorded tracks (each with a name and an instrument to transcribe it with) and records into them;
every recording is a new take of its track, a version, and the newest sounds unless another is chosen.
`TakeRecorder` gathers the audio input's blocks and, for each one, the work position playback was at. `align_capture`
subtracts the calibrated latency and brings the take to the work's timeline, and `save_take` saves it as a
mono FLAC with the silence in front, so the mixer reads it like any other track (same frame zero as the work).
`takes.json` lists the tracks and their takes (docs/formats.md, "Recorded tracks and takes").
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

FORMAT_VERSION = 2
# takes.json before recorded tracks: a flat list of takes, each one becomes a track of its own when read.
FLAT_FORMAT_VERSION = 1
TAKE_PREFIX = "take-"
TAKE_SUBTYPE = "PCM_16"
TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S"


class TakesError(CodedError):
    """takes.json or a take could not be read or written."""


@dataclass(frozen=True)
class Take:
    """A take (a version of a recorded track): `file` is relative to the takes folder and `start_seconds` says where
    the sound starts in the work (the file already carries that silence in front). `track` is the id of its track."""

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
    track: str = ""

    @property
    def has_video(self) -> bool:
        return bool(self.video_file)

    @property
    def end_seconds(self) -> float:
        return self.start_seconds + self.duration_seconds


@dataclass(frozen=True)
class RecordedTrack:
    """A track the person records into: its name, the instrument entry it is transcribed with (empty: none chosen)
    and the take that sounds (empty while it has none)."""

    id: str
    name: str
    instrument: str = ""
    active_take: str = ""

    @property
    def term(self) -> str:
        """The name the track enters the mixer, the lanes and the Part menu with (key of its M, S and volume)."""
        return take_term(self.id)


@dataclass(frozen=True)
class TakesDocument:
    """takes.json: the recorded tracks, in the order they were added, and all their takes, oldest first."""

    tracks: tuple[RecordedTrack, ...] = ()
    takes: tuple[Take, ...] = ()

    def track(self, track_id: str) -> RecordedTrack | None:
        return next((track for track in self.tracks if track.id == track_id), None)

    def track_of_term(self, term: str) -> RecordedTrack | None:
        return self.track(track_id_of(term)) if is_recorded_track(term) else None

    def takes_of(self, track_id: str) -> list[Take]:
        return [take for take in self.takes if take.track == track_id]

    def take(self, take_id: str) -> Take | None:
        return next((take for take in self.takes if take.id == take_id), None)

    def active_take(self, track: RecordedTrack) -> Take | None:
        take = self.take(track.active_take)
        return take if take is not None and take.track == track.id else None

    def sounding(self) -> list[tuple[RecordedTrack, Take]]:
        """Each track with a take and the take that sounds."""
        pairs = [(track, self.active_take(track)) for track in self.tracks]
        return [(track, take) for track, take in pairs if take is not None]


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


def take_term(track_id: str) -> str:
    return TAKE_PREFIX + track_id


def is_recorded_track(track: str) -> bool:
    """A recorded track is named `take-<id>` in the mixer and the Part menu; no separated track starts like that."""
    return track.startswith(TAKE_PREFIX)


def track_id_of(term: str) -> str:
    return term.removeprefix(TAKE_PREFIX)


def take_path(paths: WorkPaths, take: Take) -> Path:
    return paths.takes_dir / take.file


def take_lyrics_path(paths: WorkPaths, take: Take) -> Path:
    """The lyrics of a take (same schema as lyrics/lyrics.json), next to its audio; absent until transcribed."""
    return take_path(paths, take).with_suffix(".lyrics.json")


def take_video_path(paths: WorkPaths, take: Take) -> Path:
    return paths.takes_dir / take.video_file


def take_videos(paths: WorkPaths, document: TakesDocument) -> dict[str, Path]:
    """Video of the sounding take of each track that has one on disk, by the track's name in the mixer."""
    return {track.term: take_video_path(paths, take) for track, take in document.sounding()
            if take.has_video and take_video_path(paths, take).is_file()}


def take_sources(paths: WorkPaths, document: TakesDocument) -> dict[str, Path]:
    """File of the sounding take of each track, if it is on disk, by the track's name in the mixer."""
    return {track.term: take_path(paths, take) for track, take in document.sounding()
            if take_path(paths, take).is_file()}


def new_timestamp_id(created: datetime, taken: set[str]) -> str:
    """Id with the date and time; if one already exists (2 in the same second) it adds a number."""
    base = created.strftime(TIMESTAMP_FORMAT)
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


def _read_take(entry: dict, track: str) -> Take:
    return Take(str(entry["id"]), str(entry["name"]), str(entry["file"]), str(entry["created_at"]),
                float(entry["start_seconds"]), float(entry["duration_seconds"]), float(entry["latency_ms"]),
                int(entry["sample_rate"]), str(entry.get("video_file", "")),
                float(entry.get("video_start_seconds", 0.0)), track)


def read_takes_document(paths: WorkPaths) -> TakesDocument:
    """Reads takes.json; if it does not exist, there are no tracks. A file of the flat format (version 1) is read as
    one track per take, with the take's id and name, so their mixer settings (`take-<id>`) still apply."""
    path = paths.takes_file
    if not path.is_file():
        return TakesDocument()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        version = document["version"]
        if version == FLAT_FORMAT_VERSION:
            takes = tuple(_read_take(entry, str(entry["id"])) for entry in document["takes"])
            return TakesDocument(tuple(RecordedTrack(take.id, take.name, "", take.id) for take in takes), takes)
        if version != FORMAT_VERSION:
            raise TakesError("takes-version-unsupported", str(version), path=str(path))
        tracks = tuple(RecordedTrack(str(entry["id"]), str(entry["name"]), str(entry.get("instrument", "")),
                                     str(entry.get("active_take", ""))) for entry in document["tracks"])
        return TakesDocument(tracks, tuple(_read_take(entry, str(entry["track"])) for entry in document["takes"]))
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise TakesError("takes-unreadable", str(error), path=str(path)) from error


def read_takes(paths: WorkPaths) -> list[Take]:
    """All the takes of the work, oldest first."""
    return list(read_takes_document(paths).takes)


def write_takes_document(paths: WorkPaths, document: TakesDocument) -> None:
    """Atomic write: a temporary file in the same folder and a rename."""
    path = paths.takes_file
    content = {"version": FORMAT_VERSION,
               "tracks": [{"id": track.id, "name": track.name, "instrument": track.instrument,
                           "active_take": track.active_take} for track in document.tracks],
               "takes": [
        {"id": take.id, "track": take.track, "name": take.name, "file": take.file, "created_at": take.created_at,
         "start_seconds": round(take.start_seconds, 4), "duration_seconds": round(take.duration_seconds, 4),
         "latency_ms": round(take.latency_ms, 2), "sample_rate": take.sample_rate,
         **({"video_file": take.video_file, "video_start_seconds": round(take.video_start_seconds, 4)}
            if take.has_video else {})} for take in document.takes]}
    try:
        write_json_atomically(path, content)
    except OSError as error:
        raise TakesError("takes-unsaveable", str(error), path=str(path)) from error


def _require_track(document: TakesDocument, track_id: str) -> RecordedTrack:
    track = document.track(track_id)
    if track is None:
        raise TakesError("recorded-track-not-found", track_id)
    return track


def _replace_track(document: TakesDocument, track: RecordedTrack) -> TakesDocument:
    return replace(document, tracks=tuple(track if other.id == track.id else other for other in document.tracks))


def create_track(paths: WorkPaths, name: str, instrument: str, created: datetime) -> RecordedTrack:
    """Adds an empty recorded track at the end and returns it."""
    document = read_takes_document(paths)
    taken = {track.id for track in document.tracks} | {take.id for take in document.takes}
    track = RecordedTrack(new_timestamp_id(created, taken), name, instrument)
    write_takes_document(paths, replace(document, tracks=(*document.tracks, track)))
    return track


def save_take(paths: WorkPaths, track_id: str, name: str, capture: CapturedTake, latency_ms: float,
              work_sample_rate: int, created: datetime, video: CapturedVideo | None = None) -> Take:
    """Aligns the capture, brings it to the mix's rate, writes it with the silence in front and adds it to its track as
    the take that sounds (the earlier ones stay as versions). With `video`, it moves it next to the audio (same id)
    and saves its start aligned with the latency. Raises `take-empty` if nothing was left to save."""
    import soundfile
    document = read_takes_document(paths)
    track = _require_track(document, track_id)
    samples, start_seconds = align_capture(capture, latency_ms / MILLISECONDS)
    samples = resample_mono(samples, capture.sample_rate, work_sample_rate)
    if len(samples) == 0:
        raise TakesError("take-empty", "no samples after the latency")
    take_id = new_timestamp_id(created, {take.id for take in document.takes} | {other.id for other in document.tracks})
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
                len(samples) / work_sample_rate, latency_ms, work_sample_rate, video_file, video_start, track.id)
    document = _replace_track(replace(document, takes=(*document.takes, take)), replace(track, active_take=take_id))
    write_takes_document(paths, document)
    return take


def update_track(paths: WorkPaths, track_id: str, *, name: str | None = None, instrument: str | None = None,
                 active_take: str | None = None) -> TakesDocument:
    """Renames a track, changes its instrument or the take that sounds (one of its own)."""
    document = read_takes_document(paths)
    track = _require_track(document, track_id)
    if active_take is not None and active_take not in {take.id for take in document.takes_of(track_id)}:
        raise TakesError("take-not-found", active_take)
    changes = {key: value for key, value in (("name", name), ("instrument", instrument),
                                              ("active_take", active_take)) if value is not None}
    document = _replace_track(document, replace(track, **changes))
    write_takes_document(paths, document)
    return document


def remove_take(paths: WorkPaths, take_id: str) -> tuple[Take, TakesDocument]:
    """Removes a take from takes.json and leaves its files: the removed take and what remains. If it was the one that
    sounded, the newest remaining take of its track sounds; the track stays even without takes."""
    document = read_takes_document(paths)
    doomed = document.take(take_id)
    if doomed is None:
        raise TakesError("take-not-found", take_id)
    remaining = replace(document, takes=tuple(take for take in document.takes if take.id != take_id))
    track = remaining.track(doomed.track)
    if track is not None and track.active_take == take_id:
        siblings = remaining.takes_of(track.id)
        remaining = _replace_track(remaining, replace(track, active_take=siblings[-1].id if siblings else ""))
    write_takes_document(paths, remaining)
    return doomed, remaining


def remove_track(paths: WorkPaths, track_id: str) -> tuple[list[Take], TakesDocument]:
    """Removes a track and its takes from takes.json and leaves their files: the removed takes and what remains."""
    document = read_takes_document(paths)
    _require_track(document, track_id)
    doomed = document.takes_of(track_id)
    remaining = TakesDocument(tuple(track for track in document.tracks if track.id != track_id),
                              tuple(take for take in document.takes if take.track != track_id))
    write_takes_document(paths, remaining)
    return doomed, remaining


def delete_take_files(paths: WorkPaths, take: Take) -> None:
    """Deletes the audio, the lyrics and the video of a take already removed from takes.json."""
    try:
        take_path(paths, take).unlink(missing_ok=True)
        take_lyrics_path(paths, take).unlink(missing_ok=True)
        if take.has_video:
            take_video_path(paths, take).unlink(missing_ok=True)
    except OSError as error:
        raise TakesError("takes-unsaveable", str(error), path=str(take_path(paths, take))) from error


class TakeRecorder:
    """Records the audio input while the work plays. The blocks arrive from the audio thread; `work_position` returns
    the work position at that instant (the playback clock). It also keeps the peak of each block, for the waveform
    drawn while recording."""

    def __init__(self, audio_input: AudioInput, work_position: Callable[[], float]) -> None:
        self.audio_input = audio_input
        self._work_position = work_position
        self._lock = threading.Lock()
        self._blocks: list[np.ndarray] = []
        self._offsets: list[float] = []
        self._peaks: list[float] = []
        self._frames = 0
        self._sample_rate = 0
        self._is_recording = False

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    def start(self) -> None:
        """Opens the microphone and starts gathering. If it does not open, it raises the input's CodedError."""
        with self._lock:
            self._blocks, self._offsets, self._peaks, self._frames = [], [], [], 0
        self.audio_input.subscribe(self._on_block)
        self._is_recording = True

    def stop(self) -> CapturedTake:
        """Closes the microphone and hands over what was captured."""
        self._is_recording = False
        self.audio_input.unsubscribe(self._on_block)
        with self._lock:
            samples = np.concatenate(self._blocks) if self._blocks else np.zeros(0, dtype=np.float32)
            capture = CapturedTake(samples, self._sample_rate, estimate_start_seconds(self._offsets))
            self._blocks, self._offsets, self._peaks = [], [], []
        return capture

    def recorded_peaks(self) -> tuple[float, float, np.ndarray]:
        """What was recorded so far, for drawing: the work second of the first block, the seconds each block lasts and
        the peak of each block (before the latency is subtracted, which only moves it by a few milliseconds)."""
        with self._lock:
            if not self._peaks or self._sample_rate == 0:
                return 0.0, 0.0, np.zeros(0, dtype=np.float32)
            block_seconds = self._frames / len(self._peaks) / self._sample_rate
            return estimate_start_seconds(self._offsets), block_seconds, np.array(self._peaks, dtype=np.float32)

    def _on_block(self, block: np.ndarray, sample_rate: int) -> None:
        position = self._work_position()
        with self._lock:
            self._blocks.append(block.copy())
            self._peaks.append(float(np.max(np.abs(block))) if len(block) else 0.0)
            self._frames += len(block)
            self._sample_rate = sample_rate
            self._offsets.append(position - self._frames / sample_rate)


class InputLevelMeter:
    """The peak of the audio input while a track is armed, to show whether the microphone reaches it: the audio thread
    keeps the highest peak since the last reading and `take_peak` hands it over and starts again."""

    def __init__(self, audio_input: AudioInput) -> None:
        self.audio_input = audio_input
        self._lock = threading.Lock()
        self._peak = 0.0
        self._is_listening = False

    @property
    def is_listening(self) -> bool:
        return self._is_listening

    def start(self) -> None:
        """Opens the microphone (if it does not open, it raises the input's CodedError)."""
        if self._is_listening:
            return
        self.audio_input.subscribe(self._on_block)
        self._is_listening = True

    def stop(self) -> None:
        if not self._is_listening:
            return
        self._is_listening = False
        self.audio_input.unsubscribe(self._on_block)
        with self._lock:
            self._peak = 0.0

    def take_peak(self) -> float:
        with self._lock:
            peak, self._peak = self._peak, 0.0
        return peak

    def _on_block(self, block: np.ndarray, _sample_rate: int) -> None:
        peak = float(np.max(np.abs(block))) if len(block) else 0.0
        with self._lock:
            self._peak = max(self._peak, peak)
