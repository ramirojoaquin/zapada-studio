"""Notas de una pista separada con Basic Pitch (Spotify, Apache 2.0) o SwiftF0 (MIT), sobre ONNX Runtime en CPU.

Corre dentro del entorno aislado de engines/pitch; el motor de cada ficha lo elige zapada.transcription.track_notes
(`transcription_engine`) y llega con `--engine`. El modelo se carga una sola vez.

- `basic-pitch` (por omisión): lee la pista, la pasa a mono a 22050 Hz, la corta en las ventanas de 2 s con
  solapamiento que espera el modelo y las procesa por tandas. De las salidas del modelo (inicio de nota, nota y
  contorno) arma los eventos con la función de Basic Pitch, en las 2 pasadas de zapada.transcription.basic_pitch_notes, y, para
  la voz, la curva de altura continua (zapada.transcription.pitch_curve).
- `swift-f0`: seguidor de tono más su segmentación en notas, buscando la altura dentro de `--low` y `--high` (el
  rango de la ficha); ver swift_f0_notes.py.
- `--section-check` (las cabezas curadas de cuerdas frotadas y vientos): pasa primero el modelo de Basic Pitch y mide
  la polifonía (zapada.transcription.section_polyphony); si la pista es una sección da las notas de Basic Pitch, si no las del motor
  pedido, y la medida sale en `polyphony`.

Escribe los eventos crudos en JSON: el filtro de rango, la voz única y la intensidad los aplica
zapada.transcription.track_transcription en el entorno raíz (docs/formats.md, "Notas por pista").

El avance sale por el protocolo de zapada.progress (el que lanza el motor pone src/ en el PYTHONPATH). El plan lo
anuncia quien lanza el motor; acá solo se informan los pasos load-model, read-audio, transcribe y find-notes.
"""
from __future__ import annotations

import argparse
import json
from importlib import metadata
import logging
import sys
from pathlib import Path

import numpy as np
import onnxruntime
import soundfile
import soxr

import swift_f0_notes
from zapada.transcription.basic_pitch_notes import MIN_NOTE_SECONDS, NOTE_PASSES, ONSET_THRESHOLD, merge_note_passes
from zapada.errors import CodedError, run_cli
from zapada.runtime.model_downloads import file_sha256
from zapada.transcription.pitch_curve import build_pitch_curve
from zapada.progress import ProgressReporter
from zapada.transcription.section_polyphony import drop_high_overtones, frame_levels, is_section, measure_polyphony

# El paquete avisa al importarse que faltan TensorFlow, CoreML y TFLite: acá se usa solo su modelo ONNX.
logging.getLogger().setLevel(logging.ERROR)
from basic_pitch import FilenameSuffix, build_icassp_2022_model_path
from basic_pitch.constants import ANNOTATIONS_FPS, AUDIO_N_SAMPLES, AUDIO_SAMPLE_RATE, FFT_HOP
from basic_pitch.inference import unwrap_output
from basic_pitch.note_creation import model_frames_to_time, model_output_to_notes

BASIC_PITCH = "basic-pitch"
# El modelo nmp.onnx de la rueda oficial de basic-pitch 0.4.0 en PyPI.
MODEL_SHA256 = "2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec"
INPUT_NAME = "serving_default_input_2:0"
OUTPUT_NAMES = {"note": "StatefulPartitionedCall:1", "onset": "StatefulPartitionedCall:2",
                "contour": "StatefulPartitionedCall:0"}
# Cuadros de solapamiento entre ventanas, los mismos que usa basic_pitch.inference.predict.
OVERLAP_FRAMES = 30
# Ventanas por tanda: 16 midió lo mismo que 32 con menos memoria (306 s de audio en 1,1 s con 8 hilos).
BATCH_WINDOWS = 16


def load_model() -> onnxruntime.InferenceSession:
    path = Path(build_icassp_2022_model_path(FilenameSuffix.onnx))
    if not path.is_file() or file_sha256(path) != MODEL_SHA256:
        raise CodedError("pitch-model-invalid", path=str(path))
    return onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])


def read_audio(path: Path) -> np.ndarray:
    samples, sample_rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    return soxr.resample(samples.mean(axis=1), sample_rate, AUDIO_SAMPLE_RATE).astype(np.float32)


def cut_windows(audio: np.ndarray) -> np.ndarray:
    """Ventanas de AUDIO_N_SAMPLES con el mismo relleno y salto que basic_pitch.inference.get_audio_input."""
    overlap = OVERLAP_FRAMES * FFT_HOP
    hop = AUDIO_N_SAMPLES - overlap
    padded = np.concatenate([np.zeros(overlap // 2, dtype=np.float32), audio])
    starts = range(0, len(padded), hop)
    windows = np.zeros((len(starts), AUDIO_N_SAMPLES, 1), dtype=np.float32)
    for index, start in enumerate(starts):
        window = padded[start:start + AUDIO_N_SAMPLES]
        windows[index, :len(window), 0] = window
    return windows


def run_model(session: onnxruntime.InferenceSession, windows: np.ndarray, sample_count: int,
              reporter: ProgressReporter) -> dict[str, np.ndarray]:
    """Salidas del modelo para toda la pista, ya unidas como las devuelve basic_pitch.inference.run_inference."""
    names = list(OUTPUT_NAMES)
    outputs: dict[str, list[np.ndarray]] = {name: [] for name in names}
    total = len(windows)
    for first in range(0, total, BATCH_WINDOWS):
        results = session.run([OUTPUT_NAMES[name] for name in names], {INPUT_NAME: windows[first:first + BATCH_WINDOWS]})
        for name, result in zip(names, results, strict=False):
            outputs[name].append(result)
        reporter.update("transcribe", min(total, first + BATCH_WINDOWS), total, "segments")
    return {name: unwrap_output(np.concatenate(parts), sample_count, OVERLAP_FRAMES) for name, parts in outputs.items()}


def find_events(model_output: dict[str, np.ndarray]) -> list[dict]:
    """Los eventos de las 2 pasadas de zapada.transcription.basic_pitch_notes (NOTE_PASSES) sobre la misma salida del modelo, unidos
    con su regla (merge_note_passes)."""
    passes = []
    for frame_threshold, has_melodia in NOTE_PASSES:
        _, notes = model_output_to_notes(model_output, onset_thresh=ONSET_THRESHOLD, frame_thresh=frame_threshold,
                                         min_note_len=max(1, round(MIN_NOTE_SECONDS * ANNOTATIONS_FPS)),
                                         include_pitch_bends=False, melodia_trick=has_melodia)
        passes.append([{"pitch": int(pitch), "start": float(start), "end": float(end), "amplitude": float(amplitude)}
                       for start, end, pitch, amplitude, _ in notes])
    sustained, attack = passes
    return [{"pitch": event["pitch"], "start": round(event["start"], 4), "end": round(event["end"], 4),
             "amplitude": round(event["amplitude"], 4)} for event in merge_note_passes(sustained, attack)]


def run_basic_pitch(session: onnxruntime.InferenceSession, audio: np.ndarray,
                    reporter: ProgressReporter) -> dict[str, np.ndarray]:
    windows = cut_windows(audio)
    reporter.update("transcribe", 0, len(windows), "segments")
    return run_model(session, windows, len(audio), reporter)


def basic_pitch_payload(model_output: dict[str, np.ndarray], has_curve: bool) -> dict:
    payload = {"engine": BASIC_PITCH, "engine_version": metadata.version("basic-pitch"),
               "events": find_events(model_output)}
    if has_curve:
        contour = model_output["contour"]
        payload["pitch_curve"] = build_pitch_curve(contour, model_frames_to_time(contour.shape[0]))
    return payload


def swift_f0_payload(frames: swift_f0_notes.PitchResult, has_curve: bool) -> dict:
    payload = {"engine": swift_f0_notes.ENGINE, "engine_version": swift_f0_notes.engine_version(),
               "events": swift_f0_notes.find_events(frames)}
    if has_curve:
        payload["pitch_curve"] = swift_f0_notes.build_curve(frames)
    return payload


def model_polyphony(model_output: dict[str, np.ndarray], audio: np.ndarray) -> float:
    """La polifonía de la pista (zapada.transcription.section_polyphony) sobre la salida "nota" del modelo y el nivel de cada cuadro."""
    note = model_output["note"]
    return measure_polyphony(note, frame_levels(audio, AUDIO_SAMPLE_RATE / ANNOTATIONS_FPS, note.shape[0]))


def transcribe_basic_pitch(audio_path: Path, output_path: Path, has_curve: bool, reporter: ProgressReporter) -> None:
    with reporter.step("load-model"):
        session = load_model()
    with reporter.step("read-audio"):
        audio = read_audio(audio_path)
    with reporter.step("transcribe"):
        model_output = run_basic_pitch(session, audio, reporter)
    with reporter.step("find-notes"):
        write_payload(output_path, basic_pitch_payload(model_output, has_curve))


def transcribe_swift_f0(audio_path: Path, output_path: Path, has_curve: bool, low: int | None, high: int | None,
                        reporter: ProgressReporter) -> None:
    with reporter.step("load-model"):
        detector = swift_f0_notes.load_detector()
    with reporter.step("read-audio"):
        audio = swift_f0_notes.read_audio(audio_path)
    with reporter.step("transcribe"):
        frames = swift_f0_notes.track_pitch(detector, audio, low, high, reporter)
    with reporter.step("find-notes"):
        write_payload(output_path, swift_f0_payload(frames, has_curve))


def transcribe_checking_section(audio_path: Path, output_path: Path, engine: str, has_curve: bool, low: int | None,
                                high: int | None, reporter: ProgressReporter) -> None:
    """Con `--section-check`: mide la polifonía con Basic Pitch y, si la pista es una sección, da sus notas sin los
    armónicos altos (zapada.transcription.section_polyphony) aunque el motor pedido sea SwiftF0; si es una línea sola, da las del
    motor pedido. La medida va en `polyphony`."""
    with reporter.step("load-model"):
        session = load_model()
        detector = swift_f0_notes.load_detector() if engine == swift_f0_notes.ENGINE else None
    with reporter.step("read-audio"):
        audio = read_audio(audio_path)
    with reporter.step("transcribe"):
        model_output = run_basic_pitch(session, audio, reporter)
        polyphony = model_polyphony(model_output, audio)
        is_a_section = is_section(polyphony)
        uses_basic_pitch = detector is None or is_a_section
        if not uses_basic_pitch:
            frames = swift_f0_notes.track_pitch(detector, swift_f0_notes.read_audio(audio_path), low, high, reporter)
    with reporter.step("find-notes"):
        payload = basic_pitch_payload(model_output, has_curve) if uses_basic_pitch else swift_f0_payload(frames,
                                                                                                         has_curve)
        if is_a_section:
            payload["events"] = drop_high_overtones(payload["events"])
        write_payload(output_path, {**payload, "polyphony": polyphony})


def write_payload(output_path: Path, payload: dict) -> None:
    temporary = output_path.with_name(output_path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(output_path)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="transcribe_pitch", description="Notas de una pista con Basic Pitch o SwiftF0")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--engine", choices=(BASIC_PITCH, swift_f0_notes.ENGINE), default=BASIC_PITCH)
    parser.add_argument("--curve", action="store_true", help="también la curva de altura continua (voces)")
    parser.add_argument("--low", type=int, help="nota MIDI más grave de la ficha (SwiftF0 busca solo en el rango)")
    parser.add_argument("--high", type=int, help="nota MIDI más aguda de la ficha")
    parser.add_argument("--section-check", action="store_true",
                        help="medir la polifonía y, si la pista es una sección, transcribirla con Basic Pitch")
    options = parser.parse_args(arguments)
    reporter = ProgressReporter()
    if options.section_check:
        transcribe_checking_section(options.audio, options.output, options.engine, options.curve, options.low,
                                    options.high, reporter)
    elif options.engine == BASIC_PITCH:
        transcribe_basic_pitch(options.audio, options.output, options.curve, reporter)
    else:
        transcribe_swift_f0(options.audio, options.output, options.curve, options.low, options.high, reporter)
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(lambda: main(sys.argv[1:])))
