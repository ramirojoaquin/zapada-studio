"""Notes of a separated track with Transkun, for the transcribe-track stage (TRN-03: the guitar).

It runs inside the isolated environment of engines/transkun with the same functions as transcribe_audio.py (the model
2.0 shipped in the package, loaded once, on the GPU if there is one or on the CPU with ZAPADA_DEVICE=cpu). It writes the
raw events that zapada.transcription.track_transcription expects, the same ones engines/pitch gives (`pitch`, `start`,
`end` and `amplitude`, Transkun's intensity over 127); the range of the instrument sheet is applied by the stage in the
root environment and the string and fret of each note are computed by the viewers (VIS-11). The pedal is not used.

Progress goes out through the zapada.progress protocol: the plan is announced by whoever launches the engine; here the
steps load-model, read-audio, transcribe (Transkun segments) and find-notes are reported.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from importlib import metadata
from pathlib import Path

import torch
from transcribe_audio import (
    count_processed_segments,
    count_segments,
    load_model,
    read_audio,
    run_model,
    split_notes_and_pedal,
)

from zapada.errors import run_cli
from zapada.progress import ProgressReporter
from zapada.runtime.device import is_gpu_device, peak_memory_mb, select_device
from zapada.transcription.notes_io import write_text_atomically

ENGINE = "transkun"
MAX_VELOCITY = 127


def find_events(model_events) -> list[dict]:
    """Transkun notes as raw events; the pedal is not used."""
    notes, _ = split_notes_and_pedal(model_events)
    return [{"pitch": note["pitch"], "start": note["start"], "end": note["end"],
             "amplitude": round(note["velocity"] / MAX_VELOCITY, 4)} for note in notes]


def transcribe(audio_path: Path, output_path: Path, reporter: ProgressReporter) -> None:
    device = select_device(torch)
    reporter.device("transcribe", "gpu" if is_gpu_device(device) else "cpu")
    torch.set_grad_enabled(False)
    started = time.perf_counter()
    with reporter.step("load-model"):
        model = load_model(device)
    load_seconds = time.perf_counter() - started
    with reporter.step("read-audio"):
        audio = read_audio(model, audio_path)
    started = time.perf_counter()
    with reporter.step("transcribe"):
        total = count_segments(model, len(audio))
        count_processed_segments(model, total, reporter)
        reporter.update("transcribe", 0, total, "segments")
        model_events = run_model(model, device, audio)
    infer_seconds = time.perf_counter() - started
    with reporter.step("find-notes"):
        events = find_events(model_events)
        payload = {"engine": ENGINE, "engine_version": metadata.version("transkun"), "events": events}
        write_text_atomically(output_path, json.dumps(payload, ensure_ascii=False))
    # The measurement of each run stays in the job log, as in transcribe_audio.py.
    peak_gpu_mb = peak_memory_mb(torch, device)
    print(f"Transkun on {device}: model {load_seconds:.1f} s, inference {infer_seconds:.1f} s for "
          f"{len(audio) / model.fs:.1f} s of audio, {len(events)} notes, GPU peak {peak_gpu_mb:.0f} MB", file=sys.stderr)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="transcribe_events", description="Notes of a track with Transkun")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args(arguments)
    transcribe(options.audio, options.output, ProgressReporter())
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(lambda: main(sys.argv[1:])))
