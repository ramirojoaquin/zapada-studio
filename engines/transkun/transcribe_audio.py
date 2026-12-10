"""Transcribes audio.wav into a raw notes.json with Transkun (model 2.0 shipped in the package).

It runs inside the isolated environment of engines/transkun. It loads the model once and processes the whole piece in
segments on the GPU, or on the CPU if there is no GPU or the app asks for CPU only (ZAPADA_DEVICE=cpu; see
zapada.runtime.device). The final MIDI is written by notes_io from the root environment, so every MIDI follows the same
convention.

Progress goes out through the zapada.progress protocol (zapada.runtime.engines puts src/ on the PYTHONPATH): Transkun
segments processed against the total that results from the audio length.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from importlib import resources
from pathlib import Path

import moduleconf
import numpy as np
import soundfile
import soxr
import torch

from zapada.errors import run_cli
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime.device import is_gpu_device, peak_memory_mb, select_device
from zapada.transcription.notes_io import write_text_atomically

PEDAL_CONTROLLER = 64
PEDAL_MIN_SECONDS = 0.02
# The MIDI is written by zapada.runtime.engines.write_midi with notes_io from the root environment, which also reports the
# write-midi step. Source of the notes and step group of each input: the mix (audio.wav) or the separated piano track.
GROUP_BY_SOURCE = {"audio": "transcribe-audio", "piano-stem": "transcribe-piano-stem"}


def build_plan(group: str) -> tuple[PlannedStep, ...]:
    return (PlannedStep("load-model", 2, group), PlannedStep("read-audio", 1, group), PlannedStep("transcribe", 30, group),
            PlannedStep("write-notes", 1, group), PlannedStep("write-midi", 1, group))


def read_stereo_audio(audio_path: Path) -> tuple[int, np.ndarray]:
    samples, sample_rate = soundfile.read(str(audio_path), dtype="float32", always_2d=True)
    return sample_rate, samples


def read_audio(model, audio_path: Path) -> np.ndarray:
    """The audio at the sample rate of the model, with its channels."""
    sample_rate, audio = read_stereo_audio(audio_path)
    return audio if sample_rate == model.fs else soxr.resample(audio, sample_rate, model.fs)


def run_model(model, device: str, audio: np.ndarray) -> list:
    return model.transcribe(torch.from_numpy(audio).to(device), discardSecondHalf=False)


def load_model(device: str):
    package_dir = resources.files("transkun") / "pretrained"
    conf_manager = moduleconf.parseFromFile(str(package_dir / "2.0.conf"))
    model = conf_manager["Model"].module.TransKun(conf=conf_manager["Model"].config).to(device)
    checkpoint = torch.load(str(package_dir / "2.0.pt"), map_location=device)
    state = checkpoint["best_state_dict"] if "best_state_dict" in checkpoint else checkpoint["state_dict"]
    model.load_state_dict(state, strict=False)
    model.eval()
    return model


def count_segments(model, sample_count: int) -> int:
    """Segments that model.transcribe goes through: the same count as its loop (padding at the start and the end)."""
    pad_seconds = model.segmentSizeInSecond - model.segmentHopSizeInSecond
    padded = sample_count + 2 * math.ceil(pad_seconds * model.fs)
    step_size = math.ceil(model.segmentHopSizeInSecond * model.fs / model.hopSize) * model.hopSize
    return math.ceil(padded / step_size)


def count_processed_segments(model, total: int, reporter: ProgressReporter) -> None:
    """Wraps transcribeFrames (one call per segment) to report each finished segment."""
    transcribe_frames = model.transcribeFrames
    processed = 0

    def counted(*arguments, **options):
        nonlocal processed
        result = transcribe_frames(*arguments, **options)
        processed += 1
        reporter.update("transcribe", min(processed, total), total, "segments")
        return result

    model.transcribeFrames = counted


def split_notes_and_pedal(events) -> tuple[list[dict], list[dict]]:
    notes, pedal = [], []
    for event in events:
        if event.pitch > 0:
            notes.append({
                "pitch": int(event.pitch),
                "start": round(float(event.start), 4),
                "end": round(float(event.end), 4),
                "velocity": int(min(127, max(1, event.velocity))),
                "hand": None,
            })
        elif -event.pitch == PEDAL_CONTROLLER and event.end - event.start >= PEDAL_MIN_SECONDS:
            pedal.append({"start": round(float(event.start), 4), "end": round(float(event.end), 4)})
    notes.sort(key=lambda note: (note["start"], note["pitch"]))
    pedal.sort(key=lambda span: span["start"])
    return notes, pedal


def main() -> int:
    parser = argparse.ArgumentParser(description="Audio to notes with Transkun")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path, help="output notes.json")
    parser.add_argument("--source", choices=sorted(GROUP_BY_SOURCE), default="audio",
                        help="source recorded in notes.json: audio (the mix) or piano-stem (the separated piano)")
    args = parser.parse_args()

    reporter = ProgressReporter()
    reporter.plan(build_plan(GROUP_BY_SOURCE[args.source]))
    device = select_device(torch)
    reporter.device("transcribe", "gpu" if is_gpu_device(device) else "cpu")
    torch.set_grad_enabled(False)
    started = time.perf_counter()
    with reporter.step("load-model"):
        model = load_model(device)
    load_seconds = time.perf_counter() - started

    with reporter.step("read-audio"):
        audio = read_audio(model, args.audio)

    started = time.perf_counter()
    with reporter.step("transcribe"):
        total_segments = count_segments(model, len(audio))
        count_processed_segments(model, total_segments, reporter)
        reporter.update("transcribe", 0, total_segments, "segments")
        events = run_model(model, device, audio)
    infer_seconds = time.perf_counter() - started

    notes, pedal = split_notes_and_pedal(events)
    payload = {"version": 1, "source": args.source, "notes": notes, "pedal": pedal}
    with reporter.step("write-notes"):
        write_text_atomically(args.output, json.dumps(payload, ensure_ascii=False))
    peak_gpu_mb = peak_memory_mb(torch, device)
    threads = f" ({torch.get_num_threads()} threads)" if device == "cpu" else ""
    print(
        f"Transkun on {device}{threads}: model {load_seconds:.1f} s, inference {infer_seconds:.1f} s "
        f"for {len(audio) / model.fs:.1f} s of audio, {len(notes)} notes, {len(pedal)} pedal spans, "
        f"GPU peak {peak_gpu_mb:.0f} MB",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
