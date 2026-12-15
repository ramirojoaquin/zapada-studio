"""CQT spectrogram in PNG tiles for the viewer. Contract in docs/formats.md.

The CQT is computed in blocks of BLOCK_SECONDS with BLOCK_PADDING_SECONDS of context on each side, aligned to the
hop: the result matches a single pass (differences of hundredths of a dB, less than one level of the image) and the
progress is reported per block with the zapada.progress protocol.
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
from zapada.formats import SPECTROGRAM_VERSION
from zapada.progress import CPU_DEVICE, PlannedStep, ProgressReporter
from zapada.transcription.notes_io import write_text_atomically
from zapada.works.work import WorkPaths

PIXELS_PER_SECOND = 40
TILE_SECONDS = 60
MIN_PITCH = 21
MAX_PITCH = 108
BINS_PER_SEMITONE = 3
DYNAMIC_RANGE_DB = 80.0
# 20480 Hz with a hop of 512 samples gives exactly 40 columns per second, and 512 is a multiple of 2^(octaves - 1)
# as librosa requires for the CQT.
ANALYSIS_SAMPLE_RATE = 20480
HOP_LENGTH = ANALYSIS_SAMPLE_RATE // PIXELS_PER_SECOND
BLOCK_SECONDS = 30
BLOCK_PADDING_SECONDS = 4
GROUP = "analyze"


def build_plan(group: str) -> tuple[PlannedStep, ...]:
    """The steps of an analysis, in the group of the step that runs it (`analyze` or `analyze-track`)."""
    return PlannedStep("read-audio", 2, group), PlannedStep("cqt", 10, group), PlannedStep("write-tiles", 2, group)


PLAN = build_plan(GROUP)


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
    """CQT magnitude block by block; on_block(done, total) after each one.

    Block edges and context are multiples of the hop, so each column falls at the same instant as in a single pass
    (centered, one column every HOP_LENGTH samples plus the last one).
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
    """uint8 matrix (height, columns) in normalized dB; row 0 is the highest note."""
    magnitude = compute_blocked_magnitude(samples, on_block)
    decibels = librosa.amplitude_to_db(magnitude, ref=np.max, top_db=DYNAMIC_RANGE_DB)
    normalized = (decibels + DYNAMIC_RANGE_DB) / DYNAMIC_RANGE_DB
    image = np.round(np.clip(normalized, 0.0, 1.0) * 255).astype(np.uint8)
    column_count = math.ceil(duration * PIXELS_PER_SECOND)
    if image.shape[1] < column_count:
        image = np.pad(image, ((0, 0), (0, column_count - image.shape[1])))
    return np.flipud(image[:, :column_count])


def write_tiles(image: np.ndarray, output_dir: Path, duration: float, on_tile=None,
                source: dict | None = None) -> list[str]:
    """Writes the tiles and, last and atomically, the cqt.json index (with `source`, the audio file a track's
    spectrogram came from). Tiles of an earlier and longer analysis that the new index no longer names are deleted."""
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
        "version": SPECTROGRAM_VERSION,
        "duration": duration,
        "pixelsPerSecond": PIXELS_PER_SECOND,
        "tileSeconds": TILE_SECONDS,
        "minPitch": MIN_PITCH,
        "maxPitch": MAX_PITCH,
        "binsPerSemitone": BINS_PER_SEMITONE,
        "tiles": names,
        **(source or {}),
    }
    write_text_atomically(output_dir / "cqt.json", json.dumps(index_payload, indent=2))
    for stale in set(output_dir.glob("cqt-*.png")) - {output_dir / name for name in names}:
        stale.unlink()
    return names


def analyze_audio(audio_path: Path, output_dir: Path, reporter: ProgressReporter, source: dict | None = None) -> None:
    """The steps read-audio, cqt and write-tiles of PLAN over one audio file (the mix or a track)."""
    started = time.perf_counter()
    with reporter.step("read-audio"):
        samples = load_mono_samples(audio_path)
    load_seconds = time.perf_counter() - started
    duration = len(samples) / ANALYSIS_SAMPLE_RATE

    started = time.perf_counter()
    reporter.device("cqt", CPU_DEVICE)
    with reporter.step("cqt"):
        reporter.update("cqt", 0, count_blocks(len(samples)), "blocks")
        image = compute_cqt_image(samples, duration,
                                  lambda done, total: reporter.update("cqt", done, total, "blocks"))
    cqt_seconds = time.perf_counter() - started

    started = time.perf_counter()
    with reporter.step("write-tiles"):
        names = write_tiles(image, output_dir, duration,
                            lambda done, total: reporter.update("write-tiles", done, total, "tiles"), source)
    write_seconds = time.perf_counter() - started
    print(
        f"CQT: {image.shape[1]} columns x {image.shape[0]} rows in {len(names)} tiles; "
        f"read {load_seconds:.1f} s, CQT {cqt_seconds:.1f} s, write {write_seconds:.1f} s",
        file=sys.stderr,
    )


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="CQT spectrogram in tiles for the viewer")
    parser.add_argument("work_dir", type=Path, help="work folder")
    options = parser.parse_args(arguments)

    # Only audio.wav is needed: it runs while fetch is still on the video, before work.json exists.
    paths = WorkPaths(options.work_dir.expanduser().resolve())
    reporter = ProgressReporter()
    reporter.plan(PLAN)
    analyze_audio(paths.audio_file, paths.analysis_dir, reporter)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(lambda: main(sys.argv[1:])))
