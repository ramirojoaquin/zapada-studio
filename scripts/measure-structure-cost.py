"""Measures the cost of the song structure (time per minute of audio and peak RAM) over a synthesized song
repeated up to the requested duration.

Usage: uv run python scripts/measure-structure-cost.py <work-folder> [--minutes 4]
Writes in the work folder (never inside the repository) and prints time, time per minute and peak RAM.
"""
from __future__ import annotations

import argparse
import resource
import time
from pathlib import Path

import numpy as np
import soundfile

from tests.synthetic_songs import SAMPLE_RATE, render_song
from zapada.progress import ProgressReporter
from zapada.structure.analyze import analyze_structure
from zapada.works.work import WorkPaths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--minutes", type=float, default=4.0)
    arguments = parser.parse_args()
    samples, _ = render_song()
    repeats = max(1, round(arguments.minutes * 60 * SAMPLE_RATE / len(samples)))
    samples = np.tile(samples, repeats)
    paths = WorkPaths(arguments.work_dir)
    paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
    soundfile.write(str(paths.audio_file), samples, SAMPLE_RATE)
    minutes = len(samples) / SAMPLE_RATE / 60
    started = time.perf_counter()
    document = analyze_structure(paths, ProgressReporter())
    elapsed = time.perf_counter() - started
    peak_megabytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(f"audio {minutes:.2f} min, {len(document.sections)} sections, {elapsed:.2f} s, "
          f"{elapsed / minutes:.2f} s per minute of audio, peak RAM {peak_megabytes:.0f} MB")


if __name__ == "__main__":
    main()
