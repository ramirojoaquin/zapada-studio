"""Notes of a bowed-string track with YourMT3, for the transcribe-track stage.

It runs inside the isolated environment of engines/yourmt3: it downloads the weights on first use
(zapada.runtime.model_downloads, with its sha256 pinned in separation_models.json), loads the model once, on the GPU
if there is one or on the CPU with ZAPADA_DEVICE=cpu, and writes the raw events that
zapada.transcription.track_transcription expects (the same ones as engines/pitch and engines/transkun: `pitch`,
`start`, `end` and `amplitude`; see note_events.py). The range of the instrument sheet is applied by the stage in the
root environment.

Progress goes out through the zapada.progress protocol: the plan is announced by whoever launches the engine; here the
steps load-model (with the download bytes if needed), read-audio, transcribe (model segments) and find-notes are
reported. With `--serve` alone it is a worker that takes `audio output` requests on stdin and keeps the model loaded
(zapada.runtime.engine_serving).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import torch
from note_events import ENGINE, ENGINE_VERSION, MODEL_ID, find_events
from yourmt3_model import load_model, read_audio, slice_segments, transcribe_segments

from zapada.errors import run_cli
from zapada.progress import PHASE_LOADING_MODEL, ProgressReporter
from zapada.runtime.device import peak_memory_mb, progress_device, report_device, select_device
from zapada.runtime.engine_serving import SERVE_OPTION, serve_requests
from zapada.runtime.model_downloads import ensure_model_files, load_models, models_directory
from zapada.transcription.notes_io import write_text_atomically

# The models this process loaded, by device.
LOADED_MODELS: dict[str, object] = {}


def download_weights(reporter: ProgressReporter) -> Path:
    """The verified weights file; the first time it downloads it from the origin and counts its bytes in the load-model
    step."""
    model = load_models()[MODEL_ID]
    paths = ensure_model_files(list(model.files), models_directory(),
                               lambda done, total: reporter.update("load-model", done, total or None, "bytes"))
    return paths[0]


def load_model_once(device, reporter: ProgressReporter):
    """The model on the device, loaded once per process (a worker keeps it across requests)."""
    key = str(device)
    if key not in LOADED_MODELS:
        LOADED_MODELS[key] = load_model(download_weights(reporter), device)
    return LOADED_MODELS[key]


def transcribe(audio_path: Path, output_path: Path, reporter: ProgressReporter) -> None:
    device = select_device(torch)
    report_device(reporter, "transcribe", device)
    started = time.perf_counter()
    with reporter.step("load-model"):
        reporter.phase("load-model", PHASE_LOADING_MODEL, model=f"model:{MODEL_ID}", device=progress_device(device))
        model = load_model_once(device, reporter)
    load_seconds = time.perf_counter() - started
    with reporter.step("read-audio"):
        segments = slice_segments(model, read_audio(model, audio_path))
    started = time.perf_counter()
    with reporter.step("transcribe"):
        reporter.update("transcribe", 0, segments.shape[0], "segments")
        notes = transcribe_segments(model, segments, device,
                                    lambda done, total: reporter.update("transcribe", done, total, "segments"))
    infer_seconds = time.perf_counter() - started
    with reporter.step("find-notes"):
        events = find_events(notes)
        payload = {"engine": ENGINE, "engine_version": ENGINE_VERSION, "events": events}
        write_text_atomically(output_path, json.dumps(payload, ensure_ascii=False))
    # The measurement of each run stays in the job log.
    peak_gpu_mb = peak_memory_mb(torch, device)
    seconds = segments.shape[0] * segments.shape[2] / model.audio_cfg["sample_rate"]
    print(f"YourMT3 on {device}: model {load_seconds:.1f} s, inference {infer_seconds:.1f} s for {seconds:.1f} s of "
          f"audio, {len(events)} notes, GPU peak {peak_gpu_mb:.0f} MB", file=sys.stderr)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="transcribe_events", description="Notes of a track with YourMT3")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    if arguments == [SERVE_OPTION]:
        return serve_requests(lambda request: run_request(parser.parse_args(request)))
    run_request(parser.parse_args(arguments))
    return 0


def run_request(options: argparse.Namespace) -> None:
    transcribe(options.audio, options.output, ProgressReporter())


if __name__ == "__main__":
    sys.exit(run_cli(lambda: main(sys.argv[1:])))
