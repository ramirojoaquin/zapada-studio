"""Notas de una pista monofónica con SwiftF0 (MIT) y su segmentación en notas (TRN-02), sobre ONNX Runtime en CPU.

Lo usa transcribe_pitch.py (`--engine swift-f0`) con el entorno único (extra `pitch`). El modelo (`model.onnx`, que
viene en la rueda de swift-f0) se verifica por sha256 y se carga una sola vez. La altura se busca solo dentro del
rango de la ficha (con medio semitono de margen): así el seguidor no salta a una octava que el instrumento no
tiene. La pista se pasa a mono y a 16 kHz y se recorre de a ventanas de 30 s con el flujo de SwiftF0, que da lo
mismo que procesarla entera (comprobado cuadro por cuadro) y permite informar el avance. `segment_notes` (de la
misma biblioteca) parte los cuadros en notas; zapada.transcription.pitch_tracking las pasa a eventos y arma la curva de las voces.
"""
from __future__ import annotations

from importlib import metadata, resources
from pathlib import Path

import numpy as np
import soundfile
import soxr
from swift_f0 import FMAX, FMIN, FRAME_PERIOD, SAMPLE_RATE, PitchResult, SwiftF0, concat, segment_notes

from zapada.errors import CodedError
from zapada.progress import ProgressReporter
from zapada.runtime.model_downloads import file_sha256
from zapada.transcription.pitch_tracking import (
    build_frame_curve,
    normalize_peak,
    notes_to_events,
    search_band,
    shift_voicing,
)

ENGINE = "swift-f0"
# El model.onnx de la rueda oficial de swift-f0 0.3.0 en PyPI.
MODEL_SHA256 = "6385e8c2ebc3872e82c9ff5946228de44cd3be77a750ea53698b7dbfe94b0a22"
# Cuadros por ventana del flujo: los mismos que usa SwiftF0.detect (30 s).
WINDOW_FRAMES = 1875
HOP_SAMPLES = round(FRAME_PERIOD * SAMPLE_RATE)


def model_path() -> Path:
    return Path(str(resources.files("swift_f0") / "model.onnx"))


def load_detector(threads: int | None = None) -> SwiftF0:
    """El seguidor con su modelo verificado, con `threads` hilos de ONNX Runtime (None: los que elija ONNX Runtime).
    Sin espera activa entre ventanas: la máquina se comparte."""
    path = model_path()
    if not path.is_file() or file_sha256(path) != MODEL_SHA256:
        raise CodedError("pitch-model-invalid", path=str(path))
    return SwiftF0(threads=threads, spin=False)


def read_audio(path: Path) -> np.ndarray:
    """La pista en mono a 16 kHz, como la pasa SwiftF0.detect, con el pico en `pitch_tracking.INPUT_PEAK`: la confianza
    del modelo baja con el nivel y una pista separada llega baja."""
    samples, sample_rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    mono = samples.mean(axis=1)
    if sample_rate != SAMPLE_RATE:
        mono = soxr.resample(mono, sample_rate, SAMPLE_RATE).astype(np.float32)
    return normalize_peak(mono)


def track_pitch(detector: SwiftF0, audio: np.ndarray, low: int | None, high: int | None,
                reporter: ProgressReporter) -> PitchResult:
    """Altura, confianza y nivel por cuadro, buscando solo dentro del rango de la ficha."""
    fmin, fmax = search_band(low, high, FMIN, FMAX)
    stream = detector.stream(fmin, fmax)
    window = WINDOW_FRAMES * HOP_SAMPLES
    total = max(1, -(-len(audio) // window))
    parts = []
    for index, first in enumerate(range(0, len(audio), window)):
        parts.append(stream.push(audio[first:first + window], SAMPLE_RATE))
        reporter.update("transcribe", index + 1, total, "segments")
    parts.append(stream.flush())
    return concat(parts)


def find_events(frames: PitchResult) -> list[dict]:
    """Las notas de la segmentación de SwiftF0, con la confianza corrida al umbral de voz de las notas
    (`pitch_tracking.NOTE_VOICING_THRESHOLD`); la curva de las voces sigue con la calibración de SwiftF0."""
    shifted = PitchResult(frames.timestamps, frames.pitch_hz, shift_voicing(frames.confidence), frames.loudness_db)
    notes = [(note.start, note.end, note.pitch_hz) for note in segment_notes(shifted)]
    return notes_to_events(notes, frames.timestamps, frames.loudness_db)


def build_curve(frames: PitchResult) -> dict:
    return build_frame_curve(frames.timestamps, frames.pitch_hz, frames.confidence, FRAME_PERIOD)


def engine_version() -> str:
    return metadata.version("swift-f0")
