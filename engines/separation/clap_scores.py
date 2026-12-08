"""Probabilidad de cada grupo de etiquetas (piano, orquesta, muchos instrumentos) con CLAP, para detectar el modo.

Corre dentro del entorno propio de etiquetado (CLAP general de LAION). Mide 6 ventanas de 10 s repartidas
por toda la pieza a 48 kHz y promedia la probabilidad de cada grupo (la suma de la de sus etiquetas).
Uso: clap_scores.py <audio> <salida.json>. Las etiquetas salen de zapada.works.modes.CLAP_LABELS.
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

from zapada.works.modes import CLAP_GROUPS, CLAP_LABELS

MODEL_NAME = "laion/larger_clap_general"
SAMPLE_RATE = 48000
WINDOW_SECONDS = 10
WINDOW_COUNT = 6


def probe_duration(path: Path) -> float:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                            capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


def read_window(path: Path, start: float) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.2f}", "-t", str(WINDOW_SECONDS), "-i", str(path),
                          "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def window_starts(duration: float) -> list[float]:
    """Inicio de cada ventana: repartidas por la pieza, centradas en su tramo (una pieza corta usa el principio)."""
    usable = max(duration - WINDOW_SECONDS, 0.0)
    return [usable * (index + 0.5) / WINDOW_COUNT for index in range(WINDOW_COUNT)]


def normalized(features) -> torch.Tensor:
    embedding = getattr(features, "pooler_output", features)
    return embedding / embedding.norm(dim=-1, keepdim=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Puntajes de CLAP por grupo")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    started = time.perf_counter()
    processor = ClapProcessor.from_pretrained(MODEL_NAME)
    model = ClapModel.from_pretrained(MODEL_NAME).eval()
    labels = [(group, label) for group in CLAP_GROUPS for label in CLAP_LABELS[group]]
    with torch.no_grad():
        text_inputs = processor(text=[f"the sound of {label}" for _, label in labels], return_tensors="pt", padding=True)
        text_embeddings = normalized(model.get_text_features(**text_inputs))
        per_window = []
        for start in window_starts(probe_duration(args.audio)):
            audio_inputs = processor(audio=[read_window(args.audio, start)], sampling_rate=SAMPLE_RATE, return_tensors="pt")
            embedding = normalized(model.get_audio_features(**audio_inputs))
            probabilities = (model.logit_scale_a.exp() * embedding @ text_embeddings.T).softmax(dim=-1)[0].numpy()
            per_window.append({group: float(sum(p for p, (name, _) in zip(probabilities, labels, strict=False) if name == group))
                               for group in CLAP_GROUPS})
    scores = {group: float(np.mean([window[group] for window in per_window])) for group in CLAP_GROUPS}
    args.output.write_text(json.dumps({"scores": scores, "windows": per_window, "model": MODEL_NAME,
                                       "seconds": round(time.perf_counter() - started, 1)}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
