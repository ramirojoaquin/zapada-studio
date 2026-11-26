"""Transcribe audio.wav a notes.json crudo con Transkun (modelo 2.0 incluido en el paquete).

Corre dentro del entorno aislado de engines/transkun. Carga el modelo una sola vez
y procesa la pieza completa en segmentos por GPU. El MIDI final lo escribe notes_io
desde el entorno raiz, para que todos los MIDI sigan la misma convencion.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from importlib import resources
from pathlib import Path

import moduleconf
import numpy as np
import soundfile
import soxr
import torch

PEDAL_CONTROLLER = 64
PEDAL_MIN_SECONDS = 0.02


def read_stereo_audio(audio_path: Path) -> tuple[int, np.ndarray]:
    samples, sample_rate = soundfile.read(str(audio_path), dtype="float32", always_2d=True)
    return sample_rate, samples


def load_model(device: str):
    package_dir = resources.files("transkun") / "pretrained"
    conf_manager = moduleconf.parseFromFile(str(package_dir / "2.0.conf"))
    model = conf_manager["Model"].module.TransKun(conf=conf_manager["Model"].config).to(device)
    checkpoint = torch.load(str(package_dir / "2.0.pt"), map_location=device)
    state = checkpoint["best_state_dict"] if "best_state_dict" in checkpoint else checkpoint["state_dict"]
    model.load_state_dict(state, strict=False)
    model.eval()
    return model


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
    parser = argparse.ArgumentParser(description="Audio a notas con Transkun")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path, help="notes.json de salida")
    parser.add_argument("--start", type=float, default=0.0, help="segundo inicial (para pruebas)")
    parser.add_argument("--seconds", type=float, default=0.0, help="duracion a procesar, 0 = todo")
    args = parser.parse_args()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.set_grad_enabled(False)
    started = time.perf_counter()
    model = load_model(device)
    load_seconds = time.perf_counter() - started

    sample_rate, audio = read_stereo_audio(args.audio)
    if args.seconds > 0:
        first = int(args.start * sample_rate)
        audio = audio[first:first + int(args.seconds * sample_rate)]
    if sample_rate != model.fs:
        audio = soxr.resample(audio, sample_rate, model.fs)

    started = time.perf_counter()
    events = model.transcribe(torch.from_numpy(audio).to(device), discardSecondHalf=False)
    infer_seconds = time.perf_counter() - started

    notes, pedal = split_notes_and_pedal(events)
    offset = args.start if args.seconds > 0 else 0.0
    for note in notes:
        note["start"] = round(note["start"] + offset, 4)
        note["end"] = round(note["end"] + offset, 4)
    for span in pedal:
        span["start"] = round(span["start"] + offset, 4)
        span["end"] = round(span["end"] + offset, 4)

    payload = {"version": 1, "source": "audio", "notes": notes, "pedal": pedal}
    args.output.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    peak_gpu_mb = torch.cuda.max_memory_allocated() / 2**20 if device == "cuda" else 0.0
    print(
        f"Transkun en {device}: modelo {load_seconds:.1f} s, inferencia {infer_seconds:.1f} s "
        f"para {len(audio) / model.fs:.1f} s de audio, {len(notes)} notas, {len(pedal)} tramos de pedal, "
        f"pico GPU {peak_gpu_mb:.0f} MB",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
