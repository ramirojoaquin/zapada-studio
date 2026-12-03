"""Proceso de trabajo de scripts/bench-transcription.py: un motor de notas con el modelo cargado una sola vez.

Lee por la entrada estándar una pista por línea (JSON `{"key", "audio", "low", "high"}`, el rango MIDI de la ficha) y
escribe por la salida estándar una línea JSON por pista con los eventos crudos (`pitch`, `start`, `end`,
`amplitude`, los mismos que escribe engines/pitch), lo que tardó y el pico de RAM del proceso.

Motores (`--engine`):
- `basic-pitch`: el de la app. Corre en el entorno de engines/pitch (con src/ y engines/pitch en el PYTHONPATH) y usa
  las funciones de `transcribe_pitch` en el mismo orden que `transcribe_pitch.transcribe` (read_audio, cut_windows,
  run_model y find_events). La única diferencia es la sesión de ONNX Runtime: acá con `--threads` hilos (1 por
  omisión, para correr un proceso por núcleo); el modelo y su control de sha256 son los mismos.
- `swift-f0`: solo para comparar (no lo usa la app). SwiftF0 (MIT) con su segmentación en notas
  (`segment_notes`), en un entorno aparte que tenga `swift-f0`, `soundfile` y `soxr`. Busca la altura dentro del
  rango de la ficha; como no da intensidad, cada nota lleva la confianza media de sus cuadros.
- `transkun`: solo para comparar en la guitarra (la línea base de TRN-03). El modelo de piano de la app, en el
  entorno de engines/transkun (con engines/transkun en el PYTHONPATH), en la GPU si hay.
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import time
from collections.abc import Callable
from pathlib import Path

EngineRun = Callable[[dict], tuple[list[dict], float]]


def load_basic_pitch(threads: int) -> EngineRun:
    import onnxruntime
    import transcribe_pitch
    from basic_pitch import FilenameSuffix, build_icassp_2022_model_path

    from zapada.errors import CodedError
    from zapada.progress import ProgressReporter

    path = Path(build_icassp_2022_model_path(FilenameSuffix.onnx))
    if not path.is_file() or transcribe_pitch.file_sha256(path) != transcribe_pitch.MODEL_SHA256:
        raise CodedError("pitch-model-invalid", path=str(path))
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    session = onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    reporter = ProgressReporter(stream=open(os.devnull, "w", encoding="utf-8"))

    def run(request: dict) -> tuple[list[dict], float]:
        audio = transcribe_pitch.read_audio(Path(request["audio"]))
        with reporter.step("transcribe"):
            windows = transcribe_pitch.cut_windows(audio)
            model_output = transcribe_pitch.run_model(session, windows, len(audio), reporter)
        return transcribe_pitch.find_events(model_output), len(audio) / transcribe_pitch.AUDIO_SAMPLE_RATE

    return run


def load_swift_f0(threads: int) -> EngineRun:
    import numpy as np
    import soundfile
    from swift_f0 import FMAX, FMIN, SwiftF0, segment_notes

    detector = SwiftF0(threads=threads, spin=False)

    def to_hz(midi: int | None, default: float) -> float:
        return default if midi is None else 440.0 * 2.0 ** ((midi - 69) / 12)

    def run(request: dict) -> tuple[list[dict], float]:
        samples, sample_rate = soundfile.read(request["audio"], dtype="float32", always_2d=True)
        # Medio semitono de margen a cada lado del rango de la ficha, dentro del rango del modelo.
        low = max(FMIN, to_hz(request.get("low"), FMIN) * 2 ** (-1 / 24))
        high = min(FMAX, to_hz(request.get("high"), FMAX) * 2 ** (1 / 24))
        result = detector.detect(samples.mean(axis=1), sample_rate, fmin=low, fmax=high)
        events = []
        for note in segment_notes(result):
            inside = (result.timestamps >= note.start) & (result.timestamps < note.end)
            confidence = float(np.mean(result.confidence[inside])) if np.any(inside) else 0.5
            events.append({"pitch": int(round(69 + 12 * np.log2(note.pitch_hz / 440.0))),
                           "start": round(float(note.start), 4), "end": round(float(note.end), 4),
                           "amplitude": round(confidence, 4)})
        return events, len(samples) / sample_rate

    return run


def load_transkun(threads: int) -> EngineRun:
    """Transkun (el modelo de piano de la app) con las funciones de engines/transkun/transcribe_audio.py, en su
    entorno y en la GPU si hay (quien lo lanza toma el candado de la GPU). `threads` no se usa."""
    import soxr
    import torch
    import transcribe_audio

    from zapada.device import select_device

    device = select_device(torch)
    torch.set_grad_enabled(False)
    model = transcribe_audio.load_model(device)

    def run(request: dict) -> tuple[list[dict], float]:
        sample_rate, audio = transcribe_audio.read_stereo_audio(Path(request["audio"]))
        seconds = len(audio) / sample_rate
        if sample_rate != model.fs:
            audio = soxr.resample(audio, sample_rate, model.fs)
        events = model.transcribe(torch.from_numpy(audio).to(device), discardSecondHalf=False)
        notes, _ = transcribe_audio.split_notes_and_pedal(events)
        return [{"pitch": note["pitch"], "start": note["start"], "end": note["end"],
                 "amplitude": note["velocity"] / 127} for note in notes], seconds

    return run


ENGINES = {"basic-pitch": load_basic_pitch, "swift-f0": load_swift_f0, "transkun": load_transkun}


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="bench-pitch-worker", description=__doc__.splitlines()[0])
    parser.add_argument("--engine", choices=sorted(ENGINES), default="basic-pitch")
    parser.add_argument("--threads", type=int, default=1, help="hilos de ONNX Runtime de este proceso")
    options = parser.parse_args(arguments)
    started = time.monotonic()
    run = ENGINES[options.engine](options.threads)
    load_seconds = time.monotonic() - started
    for line in sys.stdin:
        request = json.loads(line)
        started = time.monotonic()
        events, audio_seconds = run(request)
        answer = {"key": request["key"], "events": events, "audio_seconds": audio_seconds,
                  "seconds": time.monotonic() - started, "load_seconds": load_seconds,
                  "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024}
        sys.stdout.write(json.dumps(answer) + "\n")
        sys.stdout.flush()
        load_seconds = 0.0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
