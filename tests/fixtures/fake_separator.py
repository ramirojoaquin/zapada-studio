"""Separador de mentira para probar la etapa de separación sin modelos ni GPU: habla el mismo protocolo que
engines/separation/separate.py y deja las mismas pistas y el mismo manifiesto, con tonos en lugar de música.

Lo invoca engines/separation/run.sh a través de PIANO_LAB_SEPARATION_PYTHON (un envoltorio que descarta el primer
argumento, la ruta de separate.py). Variables: FAKE_SEPARATOR_PIANO_DBFS, nivel del piano; FAKE_SEPARATOR_FAIL, un
código de error que se informa en lugar de separar."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import soundfile

from piano_lab.errors import CodedError, run_cli
from piano_lab.progress import PlannedStep, ProgressReporter
from piano_lab.stems import ALL_STEMS, StemEntry, StemsManifest, write_manifest

SAMPLE_RATE = 44100
SECONDS = 1.0
BLOCKS = 3
GROUP = "separate-stems"
PLAN = (PlannedStep("check-memory", 1, GROUP), PlannedStep("separate-mix", 8, GROUP),
        PlannedStep("write-stems", 1, GROUP))


def write_tone(path: Path, level_dbfs: float) -> None:
    amplitude = 10 ** (level_dbfs / 20) * 2 ** 0.5
    time_axis = np.arange(int(SAMPLE_RATE * SECONDS)) / SAMPLE_RATE
    soundfile.write(str(path), amplitude * np.sin(2 * np.pi * 440 * time_axis), SAMPLE_RATE, format="FLAC")


def run_chain(stems_dir: Path) -> int:
    reporter = ProgressReporter()
    reporter.plan(PLAN)
    with reporter.step("check-memory"):
        failure = os.environ.get("FAKE_SEPARATOR_FAIL")
        if failure:
            raise CodedError(failure, "memoria simulada", free_mb=1000, needed_mb=5000)
    stems_dir.mkdir(parents=True, exist_ok=True)
    with reporter.step("separate-mix"):
        for block in range(1, BLOCKS + 1):
            reporter.update("separate-mix", block, BLOCKS, "blocks")
    piano_level = float(os.environ.get("FAKE_SEPARATOR_PIANO_DBFS", "-28"))
    with reporter.step("write-stems"):
        manifest = StemsManifest(SAMPLE_RATE, models={"fake.ckpt": ",".join(ALL_STEMS)})
        for name in ALL_STEMS:
            level = piano_level if name == "piano" else -30.0
            write_tone(stems_dir / f"{name}.flac", level)
            manifest.stems.append(StemEntry(name, f"{name}.flac", "fake.ckpt", level))
        write_manifest(stems_dir / "stems.json", manifest)
    return 0


def main() -> int:
    command, _audio, stems_dir = sys.argv[1:4]
    assert command == "chain"
    return run_chain(Path(stems_dir))


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
