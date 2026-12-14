"""Worker process of scripts/bench-transcription.py: a notes engine with the model loaded only once.

Reads one track per line from standard input (JSON `{"key", "audio", "low", "high"}`, the MIDI range of the
instrument sheet) and writes one JSON line per track to standard output with the raw events (`pitch`, `start`, `end`,
`amplitude`, the same ones engines/pitch writes), the time it took and the peak RAM of the process.

Engines (`--engine`):
- `basic-pitch`: the app one. Runs in the engines/pitch environment (with src/ and engines/pitch on the PYTHONPATH) and
  uses the functions of `transcribe_pitch` in the same order as `transcribe_pitch.transcribe` (read_audio,
  cut_windows, run_model and find_events). The only difference is the ONNX Runtime session: here with `--threads`
  threads (1 by default, to run one process per core); the model and its sha256 check are the same.
- `swift-f0`: the one for voice, bass, brass and double bass. SwiftF0 (MIT) with its note segmentation, in the
  engines/pitch environment, with the functions of `swift_f0_notes` in the same order as
  `transcribe_pitch.transcribe_swift_f0` (load_detector, read_audio, track_pitch and find_events): it looks for the
  pitch within the range of the instrument sheet. The only difference is `--threads` ONNX Runtime threads.
- `transkun`: to compare on guitar (the app transcribes it with Basic Pitch). The app model in the engines/transkun
  environment (with engines/transkun on the PYTHONPATH), with the functions of `transcribe_events` (read_audio,
  run_model and find_events), on the GPU if there is one (whoever launches it takes the GPU lock).
- `yourmt3`: the one for bowed strings (violin, viola and cello). The app model in the engines/yourmt3 environment
  (with engines/yourmt3 on the PYTHONPATH), on the GPU if there is one (whoever launches it takes the GPU lock).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

EngineRun = Callable[[dict], tuple[list[dict], float]]


def silent_reporter():
    from zapada.progress import ProgressReporter

    return ProgressReporter(stream=open(os.devnull, "w", encoding="utf-8"))


def load_basic_pitch(threads: int) -> EngineRun:
    import onnxruntime
    import transcribe_pitch
    from basic_pitch import FilenameSuffix, build_icassp_2022_model_path

    from zapada.errors import CodedError
    from zapada.runtime.model_downloads import file_sha256

    path = Path(build_icassp_2022_model_path(FilenameSuffix.onnx))
    if not path.is_file() or file_sha256(path) != transcribe_pitch.MODEL_SHA256:
        raise CodedError("pitch-model-invalid", path=str(path))
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    session = onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    reporter = silent_reporter()

    def run(request: dict) -> tuple[list[dict], float]:
        audio = transcribe_pitch.read_audio(Path(request["audio"]))
        with reporter.step("transcribe"):
            windows = transcribe_pitch.cut_windows(audio)
            model_output = transcribe_pitch.run_model(session, windows, len(audio), reporter)
        return transcribe_pitch.find_events(model_output), len(audio) / transcribe_pitch.AUDIO_SAMPLE_RATE

    return run


def load_swift_f0(threads: int) -> EngineRun:
    import swift_f0_notes

    detector = swift_f0_notes.load_detector(threads)
    reporter = silent_reporter()

    def run(request: dict) -> tuple[list[dict], float]:
        audio = swift_f0_notes.read_audio(Path(request["audio"]))
        with reporter.step("transcribe"):
            frames = swift_f0_notes.track_pitch(detector, audio, request.get("low"), request.get("high"), reporter)
        return swift_f0_notes.find_events(frames), len(audio) / swift_f0_notes.SAMPLE_RATE

    return run


def load_transkun(threads: int) -> EngineRun:
    """Transkun with the functions of engines/transkun/transcribe_events.py, in its environment and on the GPU if there
    is one (whoever launches it takes the GPU lock). `threads` is unused."""
    import torch
    import transcribe_audio
    import transcribe_events

    from zapada.runtime.device import select_device

    device = select_device(torch)
    torch.set_grad_enabled(False)
    model = transcribe_audio.load_model(device)

    def run(request: dict) -> tuple[list[dict], float]:
        audio = transcribe_events.read_audio(model, Path(request["audio"]))
        events = transcribe_events.find_events(transcribe_events.run_model(model, device, audio))
        return events, len(audio) / model.fs

    return run


def load_yourmt3(threads: int) -> EngineRun:
    """YourMT3 with the functions of engines/yourmt3, in its environment and on the GPU if there is one (whoever
    launches it takes the GPU lock): the verified weights, the model loaded once and, per track, read_audio,
    slice_segments, transcribe_segments and find_events. `threads` is unused."""
    import torch
    import transcribe_events
    import yourmt3_model
    from note_events import find_events

    from zapada.runtime.device import select_device

    device = select_device(torch)
    model = yourmt3_model.load_model(transcribe_events.download_weights(silent_reporter()), device)

    def run(request: dict) -> tuple[list[dict], float]:
        audio = yourmt3_model.read_audio(model, Path(request["audio"]))
        segments = yourmt3_model.slice_segments(model, audio)
        notes = yourmt3_model.transcribe_segments(model, segments, device, lambda done, total: None)
        return find_events(notes), audio.shape[1] / model.audio_cfg["sample_rate"]

    return run


ENGINES = {"basic-pitch": load_basic_pitch, "swift-f0": load_swift_f0, "transkun": load_transkun,
           "yourmt3": load_yourmt3}


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="bench-pitch-worker", description=__doc__.splitlines()[0])
    parser.add_argument("--engine", choices=sorted(ENGINES), default="basic-pitch")
    parser.add_argument("--threads", type=int, default=1, help="ONNX Runtime threads of this process")
    options = parser.parse_args(arguments)
    from zapada.runtime.resource_budget import read_peak_resident_mb

    started = time.monotonic()
    run = ENGINES[options.engine](options.threads)
    load_seconds = time.monotonic() - started
    for line in sys.stdin:
        request = json.loads(line)
        started = time.monotonic()
        events, audio_seconds = run(request)
        answer = {"key": request["key"], "events": events, "audio_seconds": audio_seconds,
                  "seconds": time.monotonic() - started, "load_seconds": load_seconds,
                  "peak_rss_mb": read_peak_resident_mb()}
        sys.stdout.write(json.dumps(answer) + "\n")
        sys.stdout.flush()
        load_seconds = 0.0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
