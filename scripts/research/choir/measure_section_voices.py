"""Ronda 11 D (investigación): cuántas voces simultáneas tiene una sección (coros, trompetas...) y en qué tramos.

Corre en el entorno de engines/pitch:
    PYTHONPATH=src:engines/pitch engines/pitch/.venv/bin/python scripts/research/choir/measure_section_voices.py \
        <notas.json> <audio> <salida>

Dos medidas independientes:
- notas: cuántas notas del archivo de notas de la pista suenan a la vez, en una grilla de 50 ms;
- audio: las voces por cuadro de la salida "nota" de Basic Pitch sobre el audio de la pista, con la misma regla que
  zapada.transcription.section_polyphony.frame_voices (máximos locales que no son vecinos ni armónicos de uno más fuerte).

Escribe <salida>/measure.json (resumen, curva por segundo y los tramos de más voces) y <salida>/basic_pitch.npz (las
salidas "nota", "inicio" y "contorno" del modelo, para la transcripción y la máscara armónica).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import transcribe_pitch
from basic_pitch.constants import ANNOTATIONS_FPS, AUDIO_SAMPLE_RATE

from zapada.progress import ProgressReporter
from zapada.transcription.section_polyphony import ACTIVE_BELOW_PEAK_DB, PEAK_THRESHOLD, frame_levels, frame_voices

GRID_SECONDS = 0.05
WINDOW_SECONDS = 45
# Un segundo "con varias voces" tiene la mediana de sus cuadros activos en 2 o más.
MANY_VOICES = 2


def count_note_voices(notes: list[dict], duration: float) -> np.ndarray:
    grid = np.zeros(int(np.ceil(duration / GRID_SECONDS)) + 1, dtype=np.int32)
    for note in notes:
        first, last = int(note["start"] / GRID_SECONDS), int(note["end"] / GRID_SECONDS)
        grid[first:max(first + 1, last)] += 1
    return grid


def summarize_counts(values: np.ndarray) -> dict[str, float]:
    """La parte del tiempo activo con 1, 2, 3, 4 y 5 o más voces."""
    active = values[values > 0]
    if not len(active):
        return {}
    return {str(count): round(float((np.minimum(active, 5) == count).mean()), 3) for count in range(1, 6)}


def measure_per_second(values: np.ndarray, rate: float, seconds: int) -> list[float]:
    """La mediana de voces de los cuadros activos de cada segundo (0 si el segundo casi no suena)."""
    curve = []
    for second in range(seconds):
        chunk = values[int(second * rate):int((second + 1) * rate)]
        active = chunk[chunk > 0]
        curve.append(float(np.median(active)) if len(active) >= rate * 0.25 else 0.0)
    return curve


def find_busiest_window(curve: list[float], width: int) -> int:
    scores = np.convolve(np.array(curve), np.ones(width), mode="valid")
    return int(np.argmax(scores))


def find_spans(curve: list[float], minimum: float, gap: int = 2) -> list[list[int]]:
    """Tramos de 3 s o más con curva >= minimum, uniendo huecos de hasta `gap` segundos."""
    spans: list[list[int]] = []
    for second, value in enumerate(curve):
        if value < minimum:
            continue
        if spans and second - spans[-1][1] <= gap:
            spans[-1][1] = second + 1
        else:
            spans.append([second, second + 1])
    return [span for span in spans if span[1] - span[0] >= 3]


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("notes", type=Path)
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args(arguments)
    options.output.mkdir(parents=True, exist_ok=True)

    notes = json.loads(options.notes.read_text())["notes"]
    audio = transcribe_pitch.read_audio(options.audio)
    duration = len(audio) / AUDIO_SAMPLE_RATE
    seconds = int(duration)

    session = transcribe_pitch.load_model()
    with open(os.devnull, "w") as quiet:
        reporter = ProgressReporter(quiet)
        reporter.start("transcribe")
        model_output = transcribe_pitch.run_basic_pitch(session, audio, reporter)
    note = model_output["note"]
    np.savez_compressed(options.output / "basic_pitch.npz", **model_output)
    levels = frame_levels(audio, AUDIO_SAMPLE_RATE / ANNOTATIONS_FPS, note.shape[0])
    active = (levels > levels.max() - ACTIVE_BELOW_PEAK_DB) & (note.max(axis=1) >= PEAK_THRESHOLD)
    audio_voices = np.array([frame_voices(frame) if is_active else 0 for frame, is_active in zip(note, active, strict=False)])

    note_voices = count_note_voices(notes, duration)
    note_curve = measure_per_second(note_voices, 1 / GRID_SECONDS, seconds)
    audio_curve = measure_per_second(audio_voices, ANNOTATIONS_FPS, seconds)
    busiest = find_busiest_window(audio_curve, WINDOW_SECONDS)
    report = {
        "duration": round(duration, 2),
        "notes": len(notes),
        "notes_share": summarize_counts(note_voices),
        "audio_share": summarize_counts(audio_voices),
        "notes_max": int(note_voices.max()),
        "audio_max": int(audio_voices.max()),
        "audio_active_seconds": round(float(active.sum()) / ANNOTATIONS_FPS, 1),
        "notes_curve": note_curve,
        "audio_curve": audio_curve,
        "spans_audio_2plus": find_spans(audio_curve, MANY_VOICES),
        "spans_notes_2plus": find_spans(note_curve, MANY_VOICES),
        "busiest_window": [busiest, busiest + WINDOW_SECONDS],
    }
    (options.output / "measure.json").write_text(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
