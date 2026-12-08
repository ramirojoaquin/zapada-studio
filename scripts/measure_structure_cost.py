"""Mide el costo de la estructura de la canción (tiempo por minuto de audio y RAM pico) sobre una canción sintetizada
repetida hasta la duración pedida.

Uso: python scripts/measure_structure_cost.py <carpeta-de-trabajo> [--minutes 4]
Escribe en la carpeta de trabajo (nunca dentro del repositorio) y imprime tiempo, tiempo por minuto y RAM pico.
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
    print(f"audio {minutes:.2f} min, {len(document.sections)} secciones, {elapsed:.2f} s, "
          f"{elapsed / minutes:.2f} s por minuto de audio, RAM pico {peak_megabytes:.0f} MB")


if __name__ == "__main__":
    main()
