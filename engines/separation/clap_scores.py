"""Probability of each label group (piano, orchestra, many instruments) with CLAP, to detect the mode.

Runs LAION's general CLAP in its own subprocess. It measures 6 windows of 10 s spread across the whole piece at 48 kHz
and averages the probability of each group (the sum of its labels'). Usage: clap_scores.py <audio> <output.json>.
The labels come from zapada.works.modes.CLAP_LABELS.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

import numpy as np
import torch
from transformers import ClapModel, ClapProcessor

from zapada.errors import CodedError, run_cli, tail_lines
from zapada.transcription.notes_io import write_text_atomically
from zapada.works.modes import CLAP_GROUPS, CLAP_LABELS

MODEL_NAME = "laion/larger_clap_general"
# Pinned like the other weights, so a change in the Hugging Face repository cannot alter the detection.
MODEL_REVISION = "ada0c23a36c4e8582805bb38fec3905903f18b41"
SAMPLE_RATE = 48000
WINDOW_SECONDS = 10
WINDOW_COUNT = 6


def run_ffmpeg_tool(command: list[str]) -> bytes:
    """Runs ffprobe or ffmpeg and returns its standard output; a failure carries the tail of its error output."""
    result = subprocess.run(command, capture_output=True, check=False)
    if result.returncode != 0:
        raise CodedError("detection-failed", tail_lines(result.stderr.decode(errors="replace"), 5),
                         exit_code=result.returncode)
    return result.stdout


def probe_duration(path: Path) -> float:
    output = run_ffmpeg_tool(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                              str(path)])
    return float(output.decode().strip())


def read_window(path: Path, start: float) -> np.ndarray:
    raw = run_ffmpeg_tool(["ffmpeg", "-v", "error", "-ss", f"{start:.2f}", "-t", str(WINDOW_SECONDS), "-i", str(path),
                           "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"])
    return np.frombuffer(raw, dtype=np.float32)


def window_starts(duration: float) -> list[float]:
    """Start of each window: spread across the piece, centered in its stretch (a short piece uses the beginning)."""
    usable = max(duration - WINDOW_SECONDS, 0.0)
    return [usable * (index + 0.5) / WINDOW_COUNT for index in range(WINDOW_COUNT)]


def normalized(features) -> torch.Tensor:
    embedding = getattr(features, "pooler_output", features)
    return embedding / embedding.norm(dim=-1, keepdim=True)


def group_probability(probabilities: np.ndarray, labels: list[tuple[str, str]], group: str) -> float:
    return float(sum(probability for probability, (name, _) in zip(probabilities, labels, strict=True)
                     if name == group))


def main() -> int:
    parser = argparse.ArgumentParser(description="CLAP scores per group")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    started = time.perf_counter()
    processor = ClapProcessor.from_pretrained(MODEL_NAME, revision=MODEL_REVISION)
    model = ClapModel.from_pretrained(MODEL_NAME, revision=MODEL_REVISION).eval()
    labels = [(group, label) for group in CLAP_GROUPS for label in CLAP_LABELS[group]]
    with torch.no_grad():
        text_inputs = processor(text=[f"the sound of {label}" for _, label in labels], return_tensors="pt",
                                padding=True)
        text_embeddings = normalized(model.get_text_features(**text_inputs))
        per_window = []
        for start in window_starts(probe_duration(args.audio)):
            audio_inputs = processor(audio=[read_window(args.audio, start)], sampling_rate=SAMPLE_RATE,
                                     return_tensors="pt")
            embedding = normalized(model.get_audio_features(**audio_inputs))
            probabilities = (model.logit_scale_a.exp() * embedding @ text_embeddings.T).softmax(dim=-1)[0].numpy()
            per_window.append({group: group_probability(probabilities, labels, group) for group in CLAP_GROUPS})
    scores = {group: float(np.mean([window[group] for window in per_window])) for group in CLAP_GROUPS}
    write_text_atomically(args.output, json.dumps({"scores": scores, "windows": per_window, "model": MODEL_NAME,
                                                   "seconds": round(time.perf_counter() - started, 1)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
