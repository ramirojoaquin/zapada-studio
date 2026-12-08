"""Notas de una pista de cuerdas frotadas con YourMT3, para la etapa transcribe-track (TRN-06).

Corre dentro del entorno aislado de engines/yourmt3: baja los pesos en el primer uso (zapada.runtime.model_downloads, con su
sha256 fijado en separation_models.json), carga el modelo una sola vez, en la GPU si hay o en CPU con
ZAPADA_DEVICE=cpu, y escribe los eventos crudos que espera zapada.transcription.track_transcription (los mismos que engines/pitch y
engines/transkun: `pitch`, `start`, `end` y `amplitude`; ver note_events.py). El rango de la ficha lo aplica la etapa
en el entorno raíz.

El avance sale por el protocolo de zapada.progress: el plan lo anuncia quien lanza el motor; acá se informan los
pasos load-model (con los bytes de la descarga si hace falta), read-audio, transcribe (segmentos del modelo) y
find-notes.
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
from zapada.progress import ProgressReporter
from zapada.runtime.device import select_device
from zapada.runtime.model_downloads import ensure_model_files, load_models, models_directory


def download_weights(reporter: ProgressReporter) -> Path:
    """El archivo de pesos verificado; la primera vez lo baja del origen y cuenta sus bytes en el paso load-model."""
    model = load_models()[MODEL_ID]
    paths = ensure_model_files(list(model.files), models_directory(),
                               lambda done, total: reporter.update("load-model", done, total or None, "bytes"))
    return paths[0]


def transcribe(audio_path: Path, output_path: Path, reporter: ProgressReporter) -> None:
    device = select_device(torch)
    reporter.device("transcribe", "gpu" if device == "cuda" else "cpu")
    started = time.perf_counter()
    with reporter.step("load-model"):
        model = load_model(download_weights(reporter), device)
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
        payload = {"engine": ENGINE, "engine_version": ENGINE_VERSION,
                   "events": events}
        temporary = output_path.with_name(output_path.name + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(output_path)
    # La medición de cada corrida queda en el log del trabajo.
    peak_gpu_mb = torch.cuda.max_memory_allocated() / 2**20 if device == "cuda" else 0.0
    seconds = segments.shape[0] * segments.shape[2] / model.audio_cfg["sample_rate"]
    print(f"YourMT3 en {device}: modelo {load_seconds:.1f} s, inferencia {infer_seconds:.1f} s para {seconds:.1f} s de "
          f"audio, {len(events)} notas, pico GPU {peak_gpu_mb:.0f} MB", file=sys.stderr)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="transcribe_events", description="Notas de una pista con YourMT3")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args(arguments)
    transcribe(options.audio, options.output, ProgressReporter())
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(lambda: main(sys.argv[1:])))
