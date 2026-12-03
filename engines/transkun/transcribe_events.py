"""Notas de una pista separada con Transkun, para la etapa transcribe-track (TRN-03: la guitarra).

Corre dentro del entorno aislado de engines/transkun con las mismas funciones que transcribe_audio.py (el modelo 2.0
incluido en el paquete, cargado una sola vez, en la GPU si hay o en CPU con ZAPADA_DEVICE=cpu). Escribe los eventos
crudos que espera zapada.track_transcription, los mismos que da engines/pitch (`pitch`, `start`, `end` y
`amplitude`, la intensidad de Transkun sobre 127); el rango de la ficha lo aplica la etapa en el entorno raíz y la
cuerda y el traste de cada nota los calculan los visores (VIS-11). El pedal no se usa.

El avance sale por el protocolo de zapada.progress: el plan lo anuncia quien lanza el motor; acá se informan los
pasos load-model, read-audio, transcribe (segmentos de Transkun) y find-notes.
"""
from __future__ import annotations

import argparse
import json
import sys
from importlib import metadata
from pathlib import Path

import soxr
import torch

from transcribe_audio import (count_processed_segments, count_segments, load_model, read_stereo_audio,
                              split_notes_and_pedal)
from zapada.device import select_device
from zapada.errors import run_cli
from zapada.progress import ProgressReporter

ENGINE = "transkun"
MAX_VELOCITY = 127


def notes_to_events(notes: list[dict]) -> list[dict]:
    return [{"pitch": note["pitch"], "start": note["start"], "end": note["end"],
             "amplitude": round(note["velocity"] / MAX_VELOCITY, 4)} for note in notes]


def transcribe(audio_path: Path, output_path: Path, reporter: ProgressReporter) -> None:
    device = select_device(torch)
    reporter.device("transcribe", "gpu" if device == "cuda" else "cpu")
    torch.set_grad_enabled(False)
    with reporter.step("load-model"):
        model = load_model(device)
    with reporter.step("read-audio"):
        sample_rate, audio = read_stereo_audio(audio_path)
        if sample_rate != model.fs:
            audio = soxr.resample(audio, sample_rate, model.fs)
    with reporter.step("transcribe"):
        total = count_segments(model, len(audio))
        count_processed_segments(model, total, reporter)
        reporter.update("transcribe", 0, total, "segments")
        events = model.transcribe(torch.from_numpy(audio).to(device), discardSecondHalf=False)
    with reporter.step("find-notes"):
        notes, _ = split_notes_and_pedal(events)
        payload = {"engine": ENGINE, "engine_version": metadata.version("transkun"), "events": notes_to_events(notes)}
        temporary = output_path.with_name(output_path.name + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(output_path)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="transcribe_events", description="Notas de una pista con Transkun")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args(arguments)
    transcribe(options.audio, options.output, ProgressReporter())
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(lambda: main(sys.argv[1:])))
