"""Proceso de trabajo de scripts/bench-transcription.py: un motor de notas con el modelo cargado una sola vez.

Lee por la entrada estándar una pista por línea (JSON `{"key", "audio", "low", "high"}`, el rango MIDI de la ficha) y
escribe por la salida estándar una línea JSON por pista con los eventos crudos (`pitch`, `start`, `end`,
`amplitude`, los mismos que escribe engines/pitch), lo que tardó y el pico de RAM del proceso.

Motores (`--engine`):
- `basic-pitch`: el de la app. Corre en el entorno de engines/pitch (con src/ y engines/pitch en el PYTHONPATH) y usa
  las funciones de `transcribe_pitch` en el mismo orden que `transcribe_pitch.transcribe` (read_audio, cut_windows,
  run_model y find_events). La única diferencia es la sesión de ONNX Runtime: acá con `--threads` hilos (1 por
  omisión, para correr un proceso por núcleo); el modelo y su control de sha256 son los mismos.
- `swift-f0`: el de la voz, el bajo, los metales y el contrabajo. SwiftF0 (MIT) con su segmentación en
  notas, en el entorno de engines/pitch, con las funciones de `swift_f0_notes` en el mismo orden que
  `transcribe_pitch.transcribe_swift_f0` (load_detector, read_audio, track_pitch y find_events): busca la altura
  dentro del rango de la ficha. La única diferencia es `--threads` hilos de ONNX Runtime.
- `transkun`: para comparar en la guitarra (la app la transcribe con Basic Pitch). El modelo de la app en el entorno de engines/transkun (con engines/transkun en el
  PYTHONPATH), con las funciones de `transcribe_events` (read_audio, run_model y find_events), en la GPU si hay
  (quien lo lanza toma el candado de la GPU).
- `yourmt3`: el de las cuerdas frotadas (violín, viola y violonchelo). El modelo de la app en el entorno de
  engines/yourmt3 (con engines/yourmt3 en el PYTHONPATH), en la GPU si hay (quien lo lanza toma el candado de la GPU).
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
    """Transkun con las funciones de engines/transkun/transcribe_events.py, en su entorno y en la GPU si hay (quien
    lo lanza toma el candado de la GPU). `threads` no se usa."""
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
    """YourMT3 con las funciones de engines/yourmt3, en su entorno y en la GPU si hay (quien lo lanza toma el candado
    de la GPU): los pesos verificados, el modelo cargado una vez y, por pista, read_audio, slice_segments,
    transcribe_segments y find_events. `threads` no se usa."""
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
    parser.add_argument("--threads", type=int, default=1, help="hilos de ONNX Runtime de este proceso")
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
