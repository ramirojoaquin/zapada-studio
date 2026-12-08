"""Ronda 11 D (investigación): reparte una sección en líneas y las hace escuchar.

    PYTHONPATH=src .venv/bin/python scripts/research/choir/render_section_lines.py <notas.json> <audio> \
        <basic_pitch.npz> <instrumento> <salida> [--window inicio fin]

Para cada línea (zapada.transcription.section_lines): sus notas en JSON y MIDI, su síntesis con el sonido de la ficha (el mismo que
el render `<pista>#midi` de la app) y su audio separado con una máscara armónica guiada por las notas: en cada cuadro
de la STFT del audio, cada nota que suena aporta un peine de armónicos sobre su altura fina (el contorno de Basic
Pitch, 3 bins por semitono, buscado a 1 semitono de la nota); cada línea se lleva la parte de la energía que le toca
por su peine (máscara de Wiener) y lo que no explica ninguna línea queda en el resto.

Mide además, con una mezcla sintética de las líneas (cada una sintetizada con la ficha), cuánto separa la máscara con
notas exactas: SDR de cada línea contra su síntesis sola. Y para el audio real, el solapamiento: la parte de la
energía de cada línea que cae en bins que otra línea también reclama (al menos la mitad de su peine).

Escribe <salida>/lines.json y los audios en <salida>/.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile
from scipy.signal import istft, stft

from zapada.audio.instrument_sounds import resolve_sound
from zapada.audio.part_audio import build_part_command, build_part_midi
from zapada.transcription.section_lines import count_lines, measure_voices, split_lines
from zapada.transcription.section_polyphony import drop_high_overtones

SAMPLE_RATE = 44100
FFT_SIZE = 4096
HOP = 512
HARMONICS = 24
CONTOUR_FPS = 22050 / 256
CONTOUR_BINS_PER_SEMITONE = 3
CONTOUR_LOWEST = 21
# Ancho de cada armónico: el mayor entre 1,5 bins y un cuarto de semitono (vibrato).
MIN_WIDTH_BINS = 1.5
WIDTH_SEMITONES = 0.25
# Lo que no explica ninguna línea: un piso relativo al peine más fuerte del cuadro.
RESIDUAL_FLOOR = 0.05
CHUNK_FRAMES = 1500
CONFLICT_RATIO = 0.5


def refine_f0(contour: np.ndarray, pitch: int, seconds: float) -> float:
    """La altura fina (Hz) de una nota en un instante, del máximo del contorno a 1 semitono de la nota."""
    frame = min(len(contour) - 1, int(seconds * CONTOUR_FPS))
    center = (pitch - CONTOUR_LOWEST) * CONTOUR_BINS_PER_SEMITONE
    low, high = max(0, center - CONTOUR_BINS_PER_SEMITONE), min(contour.shape[1], center + CONTOUR_BINS_PER_SEMITONE + 1)
    window = contour[frame, low:high]
    midi = pitch if not len(window) or window.max() < 0.2 else CONTOUR_LOWEST + (low + int(window.argmax())) / 3
    return 440.0 * 2 ** ((midi - 69) / 12)


def comb(frequencies: np.ndarray, f0: float) -> np.ndarray:
    bin_hz = SAMPLE_RATE / FFT_SIZE
    harmonics = np.arange(1, HARMONICS + 1)[:, None] * f0
    harmonics = harmonics[harmonics[:, 0] < SAMPLE_RATE / 2]
    widths = np.maximum(MIN_WIDTH_BINS * bin_hz, harmonics * (2 ** (WIDTH_SEMITONES / 12) - 1))
    weights = 1 / np.sqrt(np.arange(1, len(harmonics) + 1))[:, None]
    return (weights * np.exp(-0.5 * ((frequencies[None, :] - harmonics) / widths) ** 2)).sum(axis=0)


def build_line_weights(notes: list[dict], lines: list[int], line_count: int, contour: np.ndarray,
                       first_frame: int, frame_count: int) -> np.ndarray:
    """Peso de cada línea en cada bin y cuadro del tramo: (líneas, bins, cuadros)."""
    frequencies = np.arange(FFT_SIZE // 2 + 1) * SAMPLE_RATE / FFT_SIZE
    weights = np.zeros((line_count, len(frequencies), frame_count), dtype=np.float32)
    start_time, end_time = first_frame * HOP / SAMPLE_RATE, (first_frame + frame_count) * HOP / SAMPLE_RATE
    for note, line in zip(notes, lines, strict=True):
        if note["end"] <= start_time or note["start"] >= end_time:
            continue
        first = max(first_frame, int(note["start"] * SAMPLE_RATE / HOP))
        last = min(first_frame + frame_count, int(np.ceil(note["end"] * SAMPLE_RATE / HOP)))
        for frame in range(first, last):
            f0 = refine_f0(contour, note["pitch"], frame * HOP / SAMPLE_RATE)
            weights[line - 1, :, frame - first_frame] += comb(frequencies, f0)
    return weights


def separate_lines(audio: np.ndarray, notes: list[dict], lines: list[int], line_count: int,
                   contour: np.ndarray) -> tuple[list[np.ndarray], np.ndarray, list[float]]:
    """Audio de cada línea, el resto y la parte de energía en conflicto de cada línea."""
    channels = audio.T
    _, _, spectra = stft(channels, fs=SAMPLE_RATE, nperseg=FFT_SIZE, noverlap=FFT_SIZE - HOP, boundary="even")
    frames = spectra.shape[-1]
    outputs = np.zeros((line_count + 1, *spectra.shape), dtype=np.complex64)
    conflict = np.zeros(line_count)
    energy = np.zeros(line_count)
    power = np.abs(spectra).sum(axis=0) ** 2
    for first in range(0, frames, CHUNK_FRAMES):
        count = min(CHUNK_FRAMES, frames - first)
        weights = build_line_weights(notes, lines, line_count, contour, first, count) ** 2
        floor = RESIDUAL_FLOOR * weights.max(axis=(0, 1), keepdims=True)[0] + 1e-9
        total = weights.sum(axis=0) + floor
        chunk = spectra[..., first:first + count]
        for line in range(line_count):
            mask = weights[line] / total
            outputs[line, ..., first:first + count] = chunk * mask
            others = np.delete(weights, line, axis=0).max(axis=0) if line_count > 1 else np.zeros_like(mask)
            line_power = power[:, first:first + count] * mask ** 2
            energy[line] += line_power.sum()
            conflict[line] += line_power[others >= CONFLICT_RATIO * weights[line]].sum()
        outputs[line_count, ..., first:first + count] = chunk * (floor / total)
    signals = [istft(outputs[index], fs=SAMPLE_RATE, nperseg=FFT_SIZE, noverlap=FFT_SIZE - HOP,
                     boundary=True)[1].T[:len(audio)] for index in range(line_count + 1)]
    shares = [round(float(conflict[line] / energy[line]), 3) if energy[line] else 0.0 for line in range(line_count)]
    return signals[:line_count], signals[line_count], shares


def render_notes(notes: list[dict], instrument: str, output: Path) -> np.ndarray:
    sound = resolve_sound(instrument)
    with tempfile.TemporaryDirectory() as scratch:
        midi_path = Path(scratch) / "line.mid"
        build_part_midi(notes, [], sound).save(midi_path)
        subprocess.run(build_part_command(sound, midi_path, output, SAMPLE_RATE, Path(scratch)), check=True,
                       capture_output=True)
    samples, _ = soundfile.read(output, dtype="float32", always_2d=True)
    return samples[:, :2] if samples.shape[1] >= 2 else np.repeat(samples, 2, axis=1)


def measure_sdr(reference: np.ndarray, estimate: np.ndarray) -> float:
    length = min(len(reference), len(estimate))
    reference, estimate = reference[:length], estimate[:length]
    error = np.sum((reference - estimate) ** 2)
    return round(float(10 * np.log10(np.sum(reference ** 2) / max(error, 1e-12))), 2)


def write_audio(path: Path, samples: np.ndarray, window: tuple[float, float] | None) -> None:
    soundfile.write(path.with_suffix(".flac"), samples, SAMPLE_RATE)
    if window is not None:
        start, end = (int(value * SAMPLE_RATE) for value in window)
        soundfile.write(path.with_name(path.stem + "_window.flac"), samples[start:end], SAMPLE_RATE)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("notes", type=Path)
    parser.add_argument("audio", type=Path)
    parser.add_argument("model_output", type=Path)
    parser.add_argument("instrument")
    parser.add_argument("output", type=Path)
    parser.add_argument("--window", type=float, nargs=2)
    options = parser.parse_args(arguments)
    options.output.mkdir(parents=True, exist_ok=True)
    window = tuple(options.window) if options.window else None

    raw = json.loads(options.notes.read_text())["notes"]
    kept = drop_high_overtones([{**note, "amplitude": note.get("velocity", 64), "index": index}
                                for index, note in enumerate(raw)])
    notes = [raw[event["index"]] for event in kept]
    started = time.monotonic()
    line_count = count_lines(notes)
    lines = split_lines(notes, line_count)
    split_seconds = time.monotonic() - started
    contour = np.load(options.model_output)["contour"]
    audio, sample_rate = soundfile.read(options.audio, dtype="float32", always_2d=True)
    if sample_rate != SAMPLE_RATE:
        raise ValueError(f"{options.audio}: se esperaba {SAMPLE_RATE} Hz")
    write_audio(options.output / "original", audio, window)

    report: dict = {"voices": measure_voices(notes), "line_count": line_count, "notes": len(notes),
                    "dropped_overtones": len(raw) - len(notes),
                    "split_seconds": round(split_seconds, 3), "lines": []}
    renders = []
    for line in range(1, line_count + 1):
        line_notes = [note for note, assigned in zip(notes, lines, strict=True) if assigned == line]
        (options.output / f"line{line}.notes.json").write_text(json.dumps({"version": 1, "notes": line_notes}))
        synth = render_notes(line_notes, options.instrument, options.output / f"midi_line{line}.wav")
        renders.append(synth)
        write_audio(options.output / f"midi_line{line}", synth, window)
        pitches = sorted(note["pitch"] for note in line_notes)
        report["lines"].append({"line": line, "notes": len(line_notes), "pitch_median": pitches[len(pitches) // 2],
                                "pitch_low": pitches[len(pitches) // 10], "pitch_high": pitches[9 * len(pitches) // 10]})
    write_audio(options.output / "midi_all", render_notes(notes, options.instrument, options.output / "midi_all.wav"),
                window)

    started = time.monotonic()
    separated, residual, conflict = separate_lines(audio[:, :2], notes, lines, line_count, contour)
    report["mask_seconds"] = round(time.monotonic() - started, 1)
    for line, samples in enumerate(separated, start=1):
        write_audio(options.output / f"mask_line{line}", samples, window)
        report["lines"][line - 1]["conflict_share"] = conflict[line - 1]
    write_audio(options.output / "mask_residual", residual, window)

    length = min(len(render) for render in renders)
    mixture = sum(render[:length] for render in renders)
    synthetic, _, synthetic_conflict = separate_lines(mixture, notes, lines, line_count, contour)
    for line in range(line_count):
        report["lines"][line]["synthetic_sdr"] = measure_sdr(renders[line][:length], synthetic[line])
        report["lines"][line]["synthetic_conflict_share"] = synthetic_conflict[line]
    for path in options.output.glob("*.wav"):
        path.unlink()
    (options.output / "lines.json").write_text(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
