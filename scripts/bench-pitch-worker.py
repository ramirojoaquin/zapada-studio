"""Proceso de trabajo de scripts/bench-transcription.py: el motor de la app (engines/pitch) con el modelo cargado una vez.

Corre en el entorno de engines/pitch (`engines/pitch/.venv/bin/python`, con src/ y engines/pitch en el PYTHONPATH).
Lee por la entrada estándar una ruta de audio por línea (JSON `{"key": ..., "audio": ...}`) y escribe por la salida
estándar una línea JSON por pista con los eventos crudos, igual que `transcribe_pitch.transcribe` (las mismas
funciones en el mismo orden: read_audio, cut_windows, run_model y find_events), más lo que tardó y el pico de RAM.

La única diferencia con la app es la sesión de ONNX Runtime: acá usa `--threads` hilos (1 por omisión, para correr un
proceso por núcleo) y la app usa los que elija ONNX Runtime; el modelo y su sha256 son los mismos.
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import time
from pathlib import Path

import onnxruntime
import transcribe_pitch
from basic_pitch import FilenameSuffix, build_icassp_2022_model_path

from zapada.errors import CodedError
from zapada.progress import ProgressReporter


def load_session(threads: int) -> onnxruntime.InferenceSession:
    """La sesión de `transcribe_pitch.load_model`, con el mismo control del sha256, pero con `threads` hilos."""
    path = Path(build_icassp_2022_model_path(FilenameSuffix.onnx))
    if not path.is_file() or transcribe_pitch.file_sha256(path) != transcribe_pitch.MODEL_SHA256:
        raise CodedError("pitch-model-invalid", path=str(path))
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    return onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


def transcribe_events(session: onnxruntime.InferenceSession, audio_path: Path,
                      reporter: ProgressReporter) -> tuple[list[dict], float]:
    """Los eventos crudos de una pista y su duración en segundos."""
    audio = transcribe_pitch.read_audio(audio_path)
    with reporter.step("transcribe"):
        windows = transcribe_pitch.cut_windows(audio)
        model_output = transcribe_pitch.run_model(session, windows, len(audio), reporter)
    return transcribe_pitch.find_events(model_output), len(audio) / transcribe_pitch.AUDIO_SAMPLE_RATE


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="bench-pitch-worker", description=__doc__.splitlines()[0])
    parser.add_argument("--threads", type=int, default=1, help="hilos de ONNX Runtime de este proceso")
    options = parser.parse_args(arguments)
    started = time.monotonic()
    session = load_session(options.threads)
    load_seconds = time.monotonic() - started
    with open(os.devnull, "w", encoding="utf-8") as silent:
        reporter = ProgressReporter(stream=silent)
        for line in sys.stdin:
            request = json.loads(line)
            started = time.monotonic()
            events, audio_seconds = transcribe_events(session, Path(request["audio"]), reporter)
            answer = {"key": request["key"], "events": events, "audio_seconds": audio_seconds,
                      "seconds": time.monotonic() - started, "load_seconds": load_seconds,
                      "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024}
            sys.stdout.write(json.dumps(answer) + "\n")
            sys.stdout.flush()
            load_seconds = 0.0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
