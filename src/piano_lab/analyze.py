"""Espectrograma CQT en teselas PNG para el visor. Contrato en docs/formats.md."""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import cv2
import librosa
import numpy as np
import soundfile

from piano_lab.notes_io import write_text_atomically
from piano_lab.work import load_work

PIXELS_PER_SECOND = 40
TILE_SECONDS = 60
MIN_PITCH = 21
MAX_PITCH = 108
BINS_PER_SEMITONE = 3
DYNAMIC_RANGE_DB = 80.0
# 20480 Hz con salto de 512 muestras da exactamente 40 columnas por segundo, y 512 es
# multiplo de 2^(octavas - 1) como exige librosa para el CQT.
ANALYSIS_SAMPLE_RATE = 20480
HOP_LENGTH = ANALYSIS_SAMPLE_RATE // PIXELS_PER_SECOND


def load_mono_samples(audio_path: Path) -> np.ndarray:
    samples, sample_rate = soundfile.read(str(audio_path), dtype="float32", always_2d=True)
    mono = samples.mean(axis=1)
    return librosa.resample(mono, orig_sr=sample_rate, target_sr=ANALYSIS_SAMPLE_RATE)


def compute_cqt_image(samples: np.ndarray, duration: float) -> np.ndarray:
    """Matriz uint8 (altura, columnas) en dB normalizados; la fila 0 es la nota mas aguda."""
    semitone_count = MAX_PITCH - MIN_PITCH + 1
    lowest_frequency = librosa.midi_to_hz(MIN_PITCH - 1 / BINS_PER_SEMITONE)
    magnitude = np.abs(librosa.cqt(
        samples,
        sr=ANALYSIS_SAMPLE_RATE,
        hop_length=HOP_LENGTH,
        fmin=lowest_frequency,
        n_bins=semitone_count * BINS_PER_SEMITONE,
        bins_per_octave=12 * BINS_PER_SEMITONE,
    ))
    decibels = librosa.amplitude_to_db(magnitude, ref=np.max, top_db=DYNAMIC_RANGE_DB)
    normalized = (decibels + DYNAMIC_RANGE_DB) / DYNAMIC_RANGE_DB
    image = np.round(np.clip(normalized, 0.0, 1.0) * 255).astype(np.uint8)
    column_count = math.ceil(duration * PIXELS_PER_SECOND)
    if image.shape[1] < column_count:
        image = np.pad(image, ((0, 0), (0, column_count - image.shape[1])))
    return np.flipud(image[:, :column_count])


def write_tiles(image: np.ndarray, output_dir: Path, duration: float) -> list[str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    tile_width = TILE_SECONDS * PIXELS_PER_SECOND
    names: list[str] = []
    for index, first_column in enumerate(range(0, image.shape[1], tile_width)):
        name = f"cqt-{index:03d}.png"
        written, encoded = cv2.imencode(".png", image[:, first_column:first_column + tile_width])
        if not written:
            raise RuntimeError(f"No se pudo codificar la tesela {name}")
        (output_dir / name).write_bytes(encoded.tobytes())
        names.append(name)
    index_payload = {
        "version": 1,
        "duration": duration,
        "pixelsPerSecond": PIXELS_PER_SECOND,
        "tileSeconds": TILE_SECONDS,
        "minPitch": MIN_PITCH,
        "maxPitch": MAX_PITCH,
        "binsPerSemitone": BINS_PER_SEMITONE,
        "tiles": names,
    }
    write_text_atomically(output_dir / "cqt.json", json.dumps(index_payload, indent=2))
    return names


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Espectrograma CQT en teselas para el visor")
    parser.add_argument("work_dir", type=Path, help="carpeta de la obra")
    options = parser.parse_args(arguments)

    paths, work = load_work(options.work_dir)
    started = time.perf_counter()
    samples = load_mono_samples(paths.audio_file)
    load_seconds = time.perf_counter() - started

    started = time.perf_counter()
    image = compute_cqt_image(samples, float(work["duration"]))
    cqt_seconds = time.perf_counter() - started

    started = time.perf_counter()
    names = write_tiles(image, paths.analysis_dir, float(work["duration"]))
    write_seconds = time.perf_counter() - started
    print(
        f"CQT: {image.shape[1]} columnas x {image.shape[0]} filas en {len(names)} teselas; "
        f"lectura {load_seconds:.1f} s, CQT {cqt_seconds:.1f} s, escritura {write_seconds:.1f} s",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
