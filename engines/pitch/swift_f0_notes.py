"""Notes of a monophonic track with SwiftF0 (MIT) and its note segmentation, on ONNX Runtime on the CPU.

Used by transcribe_pitch.py (`--engine swift-f0`) with the single environment (extra `pitch`). The model (`model.onnx`,
shipped in the swift-f0 wheel) is verified by sha256 and loaded once. The pitch is searched only inside the range of
the instrument sheet (with half a semitone of margin): that way the tracker does not jump to an octave the instrument
does not have. The track is converted to mono at 16 kHz and walked in 30 s windows with the SwiftF0 stream, which gives
the same as processing it whole (checked frame by frame) and allows reporting progress. `segment_notes` (from the same
library) splits the frames into notes, at the usual voicing threshold and at the permissive ones;
zapada.transcription.pitch_tracking turns them into events and builds the curve of the voices.
"""
from __future__ import annotations

from importlib import metadata, resources
from pathlib import Path

import numpy as np
import soundfile
import soxr
from swift_f0 import FMAX, FMIN, FRAME_PERIOD, SAMPLE_RATE, PitchResult, SwiftF0, concat, segment_notes

from zapada.errors import CodedError
from zapada.progress import ProgressReporter
from zapada.runtime.model_downloads import file_sha256
from zapada.transcription.engine_levels import LEVEL_KEY, add_permissive_events, level_from_value
from zapada.transcription.pitch_tracking import (
    NOTE_VOICING_THRESHOLD,
    PERMISSIVE_VOICING_THRESHOLDS,
    build_frame_curve,
    normalize_peak,
    notes_to_events,
    search_band,
    shift_voicing,
)

ENGINE = "swift-f0"
# The model.onnx of the official swift-f0 0.3.0 wheel on PyPI.
MODEL_SHA256 = "6385e8c2ebc3872e82c9ff5946228de44cd3be77a750ea53698b7dbfe94b0a22"
# Frames per stream window: the same ones SwiftF0.detect uses (30 s).
WINDOW_FRAMES = 1875
HOP_SAMPLES = round(FRAME_PERIOD * SAMPLE_RATE)


def model_path() -> Path:
    return Path(str(resources.files("swift_f0") / "model.onnx"))


def load_detector(threads: int | None = None) -> SwiftF0:
    """The tracker with its verified model, with `threads` ONNX Runtime threads (None: whatever ONNX Runtime picks).
    No busy waiting between windows: the machine is shared."""
    path = model_path()
    if not path.is_file() or file_sha256(path) != MODEL_SHA256:
        raise CodedError("pitch-model-invalid", path=str(path))
    return SwiftF0(threads=threads, spin=False)


def read_audio(path: Path) -> np.ndarray:
    """The track in mono at 16 kHz, as SwiftF0.detect takes it, with the peak at `pitch_tracking.INPUT_PEAK`: the
    model's confidence drops with the level and a separated track arrives low."""
    samples, sample_rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    mono = samples.mean(axis=1)
    if sample_rate != SAMPLE_RATE:
        mono = soxr.resample(mono, sample_rate, SAMPLE_RATE).astype(np.float32)
    return normalize_peak(mono)


def track_pitch(detector: SwiftF0, audio: np.ndarray, low: int | None, high: int | None,
                reporter: ProgressReporter) -> PitchResult:
    """Pitch, confidence and level per frame, searching only inside the range of the instrument sheet."""
    fmin, fmax = search_band(low, high, FMIN, FMAX)
    stream = detector.stream(fmin, fmax)
    window = WINDOW_FRAMES * HOP_SAMPLES
    total = max(1, -(-len(audio) // window))
    parts = []
    for index, first in enumerate(range(0, len(audio), window)):
        parts.append(stream.push(audio[first:first + window], SAMPLE_RATE))
        reporter.update("transcribe", index + 1, total, "segments")
    parts.append(stream.flush())
    return concat(parts)


def segment_events(frames: PitchResult, threshold: float) -> list[dict]:
    """The notes of the SwiftF0 segmentation with the confidence shifted to a voicing threshold."""
    shifted = PitchResult(frames.timestamps, frames.pitch_hz, shift_voicing(frames.confidence, threshold),
                          frames.loudness_db)
    notes = [(note.start, note.end, note.pitch_hz) for note in segment_notes(shifted)]
    return notes_to_events(notes, frames.timestamps, frames.loudness_db)


def find_events(frames: PitchResult) -> list[dict]:
    """The notes of the SwiftF0 segmentation at the voicing threshold of the notes
    (`pitch_tracking.NOTE_VOICING_THRESHOLD`), plus those that only appear at a lower threshold
    (`pitch_tracking.PERMISSIVE_VOICING_THRESHOLDS`), with the level of the first one that gives them
    (zapada.transcription.engine_levels); the curve of the voices keeps the SwiftF0 calibration."""
    loosest = PERMISSIVE_VOICING_THRESHOLDS[-1]
    permissive = [{**event, LEVEL_KEY: level_from_value(threshold, NOTE_VOICING_THRESHOLD, loosest)}
                  for threshold in PERMISSIVE_VOICING_THRESHOLDS for event in segment_events(frames, threshold)]
    return add_permissive_events(segment_events(frames, NOTE_VOICING_THRESHOLD), permissive,
                                 lambda event: event[LEVEL_KEY])


def build_curve(frames: PitchResult) -> dict:
    return build_frame_curve(frames.timestamps, frames.pitch_hz, frames.confidence, FRAME_PERIOD)


def engine_version() -> str:
    return metadata.version("swift-f0")
