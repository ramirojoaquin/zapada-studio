"""Ronda 11 D (investigación): de qué conflicto para arriba una línea separada con zapada.transcription.line_audio deja de ser limpia.

    PYTHONPATH=src .venv/bin/python scripts/research/choir/measure_clean_lines.py <renders de la sección> <instrumento> \
        <audio de la sección>

Lee las líneas que dejó render_section_lines.py (line<N>.notes.json), sintetiza cada una con la ficha, separa la
mezcla sintética con zapada.transcription.line_audio (alturas nominales, sin contorno) y mide en ventanas de WINDOW_SECONDS, por
línea, el SDR contra su síntesis sola y la parte de su energía en conflicto. Separa también el audio real con el mismo
módulo (el que usa la app). Escribe <renders>/clean.json.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile

sys.path.insert(0, str(Path(__file__).parent))

from render_section_lines import SAMPLE_RATE, render_notes

from zapada.transcription.line_audio import CONFLICT_RATIO, FFT_SIZE, HOP, build_line_weights, separate_lines

WINDOW_SECONDS = 5.0


def window_conflicts(mixture: np.ndarray, weights: np.ndarray, frames_per_window: int) -> np.ndarray:
    """La parte en conflicto de cada línea en cada ventana: (líneas, ventanas)."""
    import librosa

    spectrum = np.abs(librosa.stft(mixture.mean(axis=1), n_fft=FFT_SIZE, hop_length=HOP))[:, :weights.shape[2]] ** 2
    total = weights.sum(axis=0) + 1e-9
    windows = weights.shape[2] // frames_per_window
    shares = np.zeros((len(weights), windows))
    for line in range(len(weights)):
        mask = weights[line] / total
        power = spectrum * mask ** 2
        others = np.delete(weights, line, axis=0).max(axis=0)
        conflicted = np.where(others >= CONFLICT_RATIO * weights[line], power, 0.0)
        for window in range(windows):
            frames = slice(window * frames_per_window, (window + 1) * frames_per_window)
            energy = power[:, frames].sum()
            shares[line, window] = conflicted[:, frames].sum() / energy if energy > 0 else np.nan
    return shares


def main(arguments: list[str]) -> int:
    folder, instrument, audio_path = Path(arguments[0]), arguments[1], Path(arguments[2])
    line_notes = [json.loads(path.read_text())["notes"] for path in sorted(folder.glob("line*.notes.json"))]
    notes = [note for group in line_notes for note in group]
    lines = [line for line, group in enumerate(line_notes, start=1) for _ in group]
    renders = [render_notes(group, instrument, folder / f"clean_line{line}.wav")
               for line, group in enumerate(line_notes, start=1)]
    length = min(len(render) for render in renders)
    renders = [render[:length] for render in renders]
    mixture = sum(renders)
    separated = separate_lines(mixture, SAMPLE_RATE, notes, lines, len(line_notes))
    weights = build_line_weights(notes, lines, len(line_notes), 1 + length // HOP, SAMPLE_RATE)
    frames_per_window = int(WINDOW_SECONDS * SAMPLE_RATE / HOP)
    conflicts = window_conflicts(mixture, weights, frames_per_window)
    samples_per_window = frames_per_window * HOP
    points = []
    for line, (reference, estimate) in enumerate(zip(renders, separated.lines, strict=False)):
        for window in range(conflicts.shape[1]):
            part = slice(window * samples_per_window, (window + 1) * samples_per_window)
            energy = float(np.sum(reference[part] ** 2))
            if energy < 1e-3 or np.isnan(conflicts[line, window]):
                continue
            error = float(np.sum((reference[part] - estimate[part]) ** 2))
            points.append({"line": line + 1, "window": window, "conflict": round(float(conflicts[line, window]), 3),
                           "sdr": round(10 * np.log10(energy / max(error, 1e-12)), 2)})
    audio, _ = soundfile.read(audio_path, dtype="float32", always_2d=True)
    started = time.monotonic()
    real = separate_lines(audio[:, :2], SAMPLE_RATE, notes, lines, len(line_notes))
    seconds = time.monotonic() - started
    for line, samples in enumerate(real.lines, start=1):
        soundfile.write(folder / f"app_line{line}.flac", samples, SAMPLE_RATE)
    for path in folder.glob("clean_line*.wav"):
        path.unlink()
    (folder / "clean.json").write_text(json.dumps({
        "synthetic_conflict_shares": separated.conflict_shares, "real_conflict_shares": real.conflict_shares,
        "real_seconds": round(seconds, 1), "points": points}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
