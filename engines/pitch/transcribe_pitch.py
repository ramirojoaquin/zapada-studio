"""Notes of a separated track with Basic Pitch (Spotify, Apache 2.0) or SwiftF0 (MIT), on ONNX Runtime on the CPU.

It runs inside the isolated environment of engines/pitch; the engine of each instrument sheet is chosen by
zapada.transcription.track_notes (`transcription_engine`) and arrives with `--engine`. The model is loaded once.

- `basic-pitch` (default): reads the track, converts it to mono at 22050 Hz, cuts it into the overlapping 2 s windows
  the model expects and processes them in batches. From the model outputs (note onset, note and contour) it builds the
  events with the Basic Pitch function, in the 2 passes of zapada.transcription.basic_pitch_notes, plus the notes only
  its permissive pass gives, with their level (zapada.transcription.engine_levels), and, for the voice, the continuous
  pitch curve (zapada.transcription.pitch_curve).
- `swift-f0`: pitch tracker plus its note segmentation, searching the pitch inside `--low` and `--high` (the range of
  the instrument sheet), with the usual voicing threshold and the permissive ones; see swift_f0_notes.py.
- `--section-check` (the curated heads of bowed strings and winds): it runs the Basic Pitch model first and measures
  the polyphony (zapada.transcription.section_polyphony); if the track is a section it gives the Basic Pitch notes,
  otherwise those of the requested engine, and the measure goes out in `polyphony`.
- `--serve` alone: a worker that takes these same arguments, one request per stdin line, keeping both models loaded
  across requests (zapada.runtime.engine_serving).

It writes the raw events as JSON: the range filter, the single voice and the intensity are applied by
zapada.transcription.track_transcription in the root environment (docs/formats.md, "Notes per track").

Progress goes out through the zapada.progress protocol (whoever launches the engine puts src/ on the PYTHONPATH). The
plan is announced by whoever launches the engine; here only the steps load-model, read-audio, transcribe and
find-notes are reported.
"""
from __future__ import annotations

import argparse
import functools
import json
import logging
import sys
from importlib import metadata
from pathlib import Path

import numpy as np
import onnxruntime
import soundfile
import soxr
import swift_f0_notes

from zapada.errors import CodedError, run_cli
from zapada.progress import CPU_DEVICE, PHASE_LOADING_MODEL, ProgressReporter
from zapada.runtime.engine_options import read_thread_limit
from zapada.runtime.engine_serving import SERVE_OPTION, serve_requests
from zapada.runtime.model_downloads import file_sha256
from zapada.transcription.basic_pitch_notes import (
    MIN_NOTE_SECONDS,
    NOTE_PASSES,
    ONSET_THRESHOLD,
    PERMISSIVE_NOTE_PASSES,
    PERMISSIVE_ONSET_THRESHOLD,
    merge_note_passes,
)
from zapada.transcription.engine_levels import add_permissive_events, level_from_value
from zapada.transcription.notes_io import write_text_atomically
from zapada.transcription.pitch_curve import build_pitch_curve
from zapada.transcription.section_polyphony import drop_high_overtones, frame_levels, is_section, measure_polyphony

# The package warns on import that TensorFlow, CoreML and TFLite are missing: only its ONNX model is used here.
logging.getLogger().setLevel(logging.ERROR)
from basic_pitch import FilenameSuffix, build_icassp_2022_model_path
from basic_pitch.constants import ANNOTATIONS_FPS, AUDIO_N_SAMPLES, AUDIO_SAMPLE_RATE, FFT_HOP
from basic_pitch.inference import unwrap_output
from basic_pitch.note_creation import MIDI_OFFSET, model_frames_to_time, model_output_to_notes

BASIC_PITCH = "basic-pitch"
# The nmp.onnx model of the official basic-pitch 0.4.0 wheel on PyPI.
MODEL_SHA256 = "2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec"
INPUT_NAME = "serving_default_input_2:0"
OUTPUT_NAMES = {"note": "StatefulPartitionedCall:1", "onset": "StatefulPartitionedCall:2",
                "contour": "StatefulPartitionedCall:0"}
# Overlap frames between windows, the same ones basic_pitch.inference.predict uses.
OVERLAP_FRAMES = 30
# Windows per batch: 16 measured the same as 32 with less memory (306 s of audio in 1.1 s with 8 threads).
BATCH_WINDOWS = 16


@functools.cache
def load_model() -> onnxruntime.InferenceSession:
    path = Path(build_icassp_2022_model_path(FilenameSuffix.onnx))
    if not path.is_file() or file_sha256(path) != MODEL_SHA256:
        raise CodedError("pitch-model-invalid", path=str(path))
    options = onnxruntime.SessionOptions()
    limit = read_thread_limit()
    if limit is not None:
        options.intra_op_num_threads = limit
    # On the CPU by design: the inference is a minor part of a part's time and the GPU ways cost more than they save
    # (docs/app.md, "Basic Pitch stays on the CPU").
    return onnxruntime.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])


@functools.cache
def load_detector() -> swift_f0_notes.SwiftF0:
    """The SwiftF0 tracker, loaded once per process (a worker keeps it across requests)."""
    return swift_f0_notes.load_detector()


def read_audio(path: Path) -> np.ndarray:
    samples, sample_rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    return soxr.resample(samples.mean(axis=1), sample_rate, AUDIO_SAMPLE_RATE).astype(np.float32)


def cut_windows(audio: np.ndarray) -> np.ndarray:
    """AUDIO_N_SAMPLES windows with the same padding and hop as basic_pitch.inference.get_audio_input."""
    overlap = OVERLAP_FRAMES * FFT_HOP
    hop = AUDIO_N_SAMPLES - overlap
    padded = np.concatenate([np.zeros(overlap // 2, dtype=np.float32), audio])
    starts = range(0, len(padded), hop)
    windows = np.zeros((len(starts), AUDIO_N_SAMPLES, 1), dtype=np.float32)
    for index, start in enumerate(starts):
        window = padded[start:start + AUDIO_N_SAMPLES]
        windows[index, :len(window), 0] = window
    return windows


def run_model(session: onnxruntime.InferenceSession, windows: np.ndarray, sample_count: int,
              reporter: ProgressReporter) -> dict[str, np.ndarray]:
    """Model outputs for the whole track, already joined as basic_pitch.inference.run_inference returns them."""
    names = list(OUTPUT_NAMES)
    outputs: dict[str, list[np.ndarray]] = {name: [] for name in names}
    total = len(windows)
    for first in range(0, total, BATCH_WINDOWS):
        results = session.run([OUTPUT_NAMES[name] for name in names],
                              {INPUT_NAME: windows[first:first + BATCH_WINDOWS]})
        for name, result in zip(names, results, strict=False):
            outputs[name].append(result)
        reporter.update("transcribe", min(total, first + BATCH_WINDOWS), total, "segments")
    return {name: unwrap_output(np.concatenate(parts), sample_count, OVERLAP_FRAMES) for name, parts in outputs.items()}


def note_passes(model_output: dict[str, np.ndarray], onset_threshold: float,
                passes: tuple[tuple[float, bool], ...]) -> list[dict]:
    """The events of the 2 passes of zapada.transcription.basic_pitch_notes over the same model output, with these
    thresholds, joined with its rule (merge_note_passes)."""
    found = []
    for frame_threshold, has_melodia in passes:
        _, notes = model_output_to_notes(model_output, onset_thresh=onset_threshold, frame_thresh=frame_threshold,
                                         min_note_len=max(1, round(MIN_NOTE_SECONDS * ANNOTATIONS_FPS)),
                                         include_pitch_bends=False, melodia_trick=has_melodia)
        found.append([{"pitch": int(pitch), "start": float(start), "end": float(end), "amplitude": float(amplitude)}
                      for start, end, pitch, amplitude, _ in notes])
    sustained, attack = found
    return merge_note_passes(sustained, attack)


def onset_peak(onsets: np.ndarray, frame_times: np.ndarray, event: dict) -> float:
    """The strongest onset probability of the event's pitch around its start (1 frame on each side)."""
    frame = int(np.searchsorted(frame_times, event["start"]))
    column = event["pitch"] - MIDI_OFFSET
    if not 0 <= column < onsets.shape[1]:
        return 0.0
    return float(onsets[max(0, frame - 1):frame + 2, column].max(initial=0.0))


def find_events(model_output: dict[str, np.ndarray]) -> list[dict]:
    """The events of the usual thresholds (NOTE_PASSES), plus those only the permissive pass gives
    (PERMISSIVE_NOTE_PASSES), each with the level its onset reaches (zapada.transcription.engine_levels)."""
    usual = note_passes(model_output, ONSET_THRESHOLD, NOTE_PASSES)
    permissive = note_passes(model_output, PERMISSIVE_ONSET_THRESHOLD, PERMISSIVE_NOTE_PASSES)
    onsets = model_output["onset"]
    frame_times = model_frames_to_time(onsets.shape[0])
    events = add_permissive_events(usual, permissive, lambda event: level_from_value(
        onset_peak(onsets, frame_times, event), ONSET_THRESHOLD, PERMISSIVE_ONSET_THRESHOLD))
    return [{"pitch": event["pitch"], "start": round(event["start"], 4), "end": round(event["end"], 4),
             "amplitude": round(event["amplitude"], 4), "level": event["level"]} for event in events]


def run_basic_pitch(session: onnxruntime.InferenceSession, audio: np.ndarray,
                    reporter: ProgressReporter) -> dict[str, np.ndarray]:
    windows = cut_windows(audio)
    reporter.update("transcribe", 0, len(windows), "segments")
    return run_model(session, windows, len(audio), reporter)


def basic_pitch_payload(model_output: dict[str, np.ndarray], has_curve: bool) -> dict:
    payload = {"engine": BASIC_PITCH, "engine_version": metadata.version("basic-pitch"),
               "events": find_events(model_output)}
    if has_curve:
        contour = model_output["contour"]
        payload["pitch_curve"] = build_pitch_curve(contour, model_frames_to_time(contour.shape[0]))
    return payload


def swift_f0_payload(frames: swift_f0_notes.PitchResult, has_curve: bool) -> dict:
    payload = {"engine": swift_f0_notes.ENGINE, "engine_version": swift_f0_notes.engine_version(),
               "events": swift_f0_notes.find_events(frames)}
    if has_curve:
        payload["pitch_curve"] = swift_f0_notes.build_curve(frames)
    return payload


def model_polyphony(model_output: dict[str, np.ndarray], audio: np.ndarray) -> float:
    """The polyphony of the track (zapada.transcription.section_polyphony) over the "note" output of the model and the
    level of each frame."""
    note = model_output["note"]
    return measure_polyphony(note, frame_levels(audio, AUDIO_SAMPLE_RATE / ANNOTATIONS_FPS, note.shape[0]))


def announce_model_load(reporter: ProgressReporter, engine: str) -> None:
    """Both pitch models run on the processor: the load step says which one it reads into memory."""
    reporter.phase("load-model", PHASE_LOADING_MODEL, model=f"engine:{engine}", device=CPU_DEVICE)


def transcribe_basic_pitch(audio_path: Path, output_path: Path, has_curve: bool, reporter: ProgressReporter) -> None:
    with reporter.step("load-model"):
        announce_model_load(reporter, BASIC_PITCH)
        session = load_model()
    with reporter.step("read-audio"):
        audio = read_audio(audio_path)
    reporter.device("transcribe", CPU_DEVICE)
    with reporter.step("transcribe"):
        model_output = run_basic_pitch(session, audio, reporter)
    with reporter.step("find-notes"):
        write_payload(output_path, basic_pitch_payload(model_output, has_curve))


def transcribe_swift_f0(audio_path: Path, output_path: Path, has_curve: bool, low: int | None, high: int | None,
                        reporter: ProgressReporter) -> None:
    with reporter.step("load-model"):
        announce_model_load(reporter, swift_f0_notes.ENGINE)
        detector = load_detector()
    with reporter.step("read-audio"):
        audio = swift_f0_notes.read_audio(audio_path)
    reporter.device("transcribe", CPU_DEVICE)
    with reporter.step("transcribe"):
        frames = swift_f0_notes.track_pitch(detector, audio, low, high, reporter)
    with reporter.step("find-notes"):
        write_payload(output_path, swift_f0_payload(frames, has_curve))


def transcribe_checking_section(audio_path: Path, output_path: Path, engine: str, has_curve: bool, low: int | None,
                                high: int | None, reporter: ProgressReporter) -> None:
    """With `--section-check`: measures the polyphony with Basic Pitch and, if the track is a section, gives its notes
    without the high overtones (zapada.transcription.section_polyphony) even if the requested engine is SwiftF0; if it
    is a single line, gives those of the requested engine. The measure goes in `polyphony`."""
    with reporter.step("load-model"):
        announce_model_load(reporter, BASIC_PITCH)
        session = load_model()
        detector = load_detector() if engine == swift_f0_notes.ENGINE else None
    with reporter.step("read-audio"):
        audio = read_audio(audio_path)
    reporter.device("transcribe", CPU_DEVICE)
    with reporter.step("transcribe"):
        model_output = run_basic_pitch(session, audio, reporter)
        polyphony = model_polyphony(model_output, audio)
        is_a_section = is_section(polyphony)
        uses_basic_pitch = detector is None or is_a_section
        if not uses_basic_pitch:
            frames = swift_f0_notes.track_pitch(detector, swift_f0_notes.read_audio(audio_path), low, high, reporter)
    with reporter.step("find-notes"):
        payload = basic_pitch_payload(model_output, has_curve) if uses_basic_pitch else swift_f0_payload(frames,
                                                                                                         has_curve)
        if is_a_section:
            payload["events"] = drop_high_overtones(payload["events"])
        write_payload(output_path, {**payload, "polyphony": polyphony})


def write_payload(output_path: Path, payload: dict) -> None:
    write_text_atomically(output_path, json.dumps(payload, ensure_ascii=False))


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="transcribe_pitch",
                                     description="Notes of a track with Basic Pitch or SwiftF0")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--engine", choices=(BASIC_PITCH, swift_f0_notes.ENGINE), default=BASIC_PITCH)
    parser.add_argument("--curve", action="store_true", help="also the continuous pitch curve (voices)")
    parser.add_argument("--low", type=int,
                        help="lowest MIDI note of the instrument sheet (SwiftF0 searches only inside the range)")
    parser.add_argument("--high", type=int, help="highest MIDI note of the instrument sheet")
    parser.add_argument("--section-check", action="store_true",
                        help="measure the polyphony and, if the track is a section, transcribe it with Basic Pitch")
    if arguments == [SERVE_OPTION]:
        return serve_requests(lambda request: transcribe(parser.parse_args(request)))
    transcribe(parser.parse_args(arguments))
    return 0


def transcribe(options: argparse.Namespace) -> None:
    reporter = ProgressReporter()
    if options.section_check:
        transcribe_checking_section(options.audio, options.output, options.engine, options.curve, options.low,
                                    options.high, reporter)
    elif options.engine == BASIC_PITCH:
        transcribe_basic_pitch(options.audio, options.output, options.curve, reporter)
    else:
        transcribe_swift_f0(options.audio, options.output, options.curve, options.low, options.high, reporter)


if __name__ == "__main__":
    sys.exit(run_cli(lambda: main(sys.argv[1:])))
