"""Espectrograma CQT en teselas PNG para el visor. Contrato en docs/formats.md.

El CQT se calcula en bloques de BLOCK_SECONDS con BLOCK_PADDING_SECONDS de contexto a cada lado, alineados al
salto: el resultado coincide con el de una sola pasada (diferencias de centésimas de dB, menos que un nivel de la
imagen) y el avance se informa por bloque con el protocolo de zapada.progress.
"""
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

from zapada.errors import CodedError, run_cli
from zapada.transcription.notes_io import write_text_atomically
from zapada.progress import PlannedStep, ProgressReporter
from zapada.works.work import WorkPaths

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
BLOCK_SECONDS = 30
BLOCK_PADDING_SECONDS = 4
GROUP = "analyze"
PLAN = (PlannedStep("read-audio", 2, GROUP), PlannedStep("cqt", 10, GROUP), PlannedStep("write-tiles", 2, GROUP))


def load_mono_samples(audio_path: Path) -> np.ndarray:
    samples, sample_rate = soundfile.read(str(audio_path), dtype="float32", always_2d=True)
    mono = samples.mean(axis=1)
    return librosa.resample(mono, orig_sr=sample_rate, target_sr=ANALYSIS_SAMPLE_RATE)


def compute_cqt_magnitude(samples: np.ndarray) -> np.ndarray:
    semitone_count = MAX_PITCH - MIN_PITCH + 1
    return np.abs(librosa.cqt(
        samples,
        sr=ANALYSIS_SAMPLE_RATE,
        hop_length=HOP_LENGTH,
        fmin=librosa.midi_to_hz(MIN_PITCH - 1 / BINS_PER_SEMITONE),
        n_bins=semitone_count * BINS_PER_SEMITONE,
        bins_per_octave=12 * BINS_PER_SEMITONE,
    ))


def count_blocks(sample_count: int) -> int:
    return max(1, math.ceil(sample_count / (BLOCK_SECONDS * ANALYSIS_SAMPLE_RATE)))


def compute_blocked_magnitude(samples: np.ndarray, on_block=None) -> np.ndarray:
    """Magnitud del CQT bloque a bloque; on_block(hechos, total) después de cada uno.

    Los bordes de bloque y el contexto son múltiplos del salto, así cada columna cae en el mismo instante que en
    el cálculo de una sola pasada (centrado, una columna cada HOP_LENGTH muestras más la del final).
    """
    block = BLOCK_SECONDS * PIXELS_PER_SECOND * HOP_LENGTH
    padding = BLOCK_PADDING_SECONDS * PIXELS_PER_SECOND * HOP_LENGTH
    total = count_blocks(len(samples))
    columns: list[np.ndarray] = []
    for index, start in enumerate(range(0, max(1, len(samples)), block)):
        low, high = max(0, start - padding), min(len(samples), start + block + padding)
        magnitude = compute_cqt_magnitude(samples[low:high])
        first = (start - low) // HOP_LENGTH
        is_last = start + block >= len(samples)
        count = magnitude.shape[1] - first if is_last else block // HOP_LENGTH
        columns.append(magnitude[:, first:first + count])
        if on_block is not None:
            on_block(index + 1, total)
    return np.concatenate(columns, axis=1)


def compute_cqt_image(samples: np.ndarray, duration: float, on_block=None) -> np.ndarray:
    """Matriz uint8 (altura, columnas) en dB normalizados; la fila 0 es la nota mas aguda."""
    magnitude = compute_blocked_magnitude(samples, on_block)
    decibels = librosa.amplitude_to_db(magnitude, ref=np.max, top_db=DYNAMIC_RANGE_DB)
    normalized = (decibels + DYNAMIC_RANGE_DB) / DYNAMIC_RANGE_DB
    image = np.round(np.clip(normalized, 0.0, 1.0) * 255).astype(np.uint8)
    column_count = math.ceil(duration * PIXELS_PER_SECOND)
    if image.shape[1] < column_count:
        image = np.pad(image, ((0, 0), (0, column_count - image.shape[1])))
    return np.flipud(image[:, :column_count])


def write_tiles(image: np.ndarray, output_dir: Path, duration: float, on_tile=None) -> list[str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    tile_width = TILE_SECONDS * PIXELS_PER_SECOND
    first_columns = range(0, image.shape[1], tile_width)
    names: list[str] = []
    for index, first_column in enumerate(first_columns):
        name = f"cqt-{index:03d}.png"
        written, encoded = cv2.imencode(".png", image[:, first_column:first_column + tile_width])
        if not written:
            raise CodedError("tile-encode-failed", tile=name)
        (output_dir / name).write_bytes(encoded.tobytes())
        names.append(name)
        if on_tile is not None:
            on_tile(index + 1, len(first_columns))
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

    # Solo necesita audio.wav: corre mientras fetch sigue con el video, cuando obra.json todavía no existe.
    paths = WorkPaths(options.work_dir.expanduser().resolve())
    reporter = ProgressReporter()
    reporter.plan(PLAN)
    started = time.perf_counter()
    with reporter.step("read-audio"):
        samples = load_mono_samples(paths.audio_file)
    load_seconds = time.perf_counter() - started
    duration = len(samples) / ANALYSIS_SAMPLE_RATE

    started = time.perf_counter()
    with reporter.step("cqt"):
        reporter.update("cqt", 0, count_blocks(len(samples)), "blocks")
        image = compute_cqt_image(samples, duration,
                                  lambda done, total: reporter.update("cqt", done, total, "blocks"))
    cqt_seconds = time.perf_counter() - started

    started = time.perf_counter()
    with reporter.step("write-tiles"):
        names = write_tiles(image, paths.analysis_dir, duration,
                            lambda done, total: reporter.update("write-tiles", done, total, "tiles"))
    write_seconds = time.perf_counter() - started
    print(
        f"CQT: {image.shape[1]} columnas x {image.shape[0]} filas en {len(names)} teselas; "
        f"lectura {load_seconds:.1f} s, CQT {cqt_seconds:.1f} s, escritura {write_seconds:.1f} s",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(lambda: main(sys.argv[1:])))
