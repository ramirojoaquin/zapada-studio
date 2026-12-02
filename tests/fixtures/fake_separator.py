"""Separador de mentira para probar la etapa de separación sin modelos ni GPU: habla el mismo protocolo que
engines/separation/separate.py y deja las mismas pistas y el mismo manifiesto, con tonos en lugar de música.

Lo invoca engines/separation/run.sh a través de PIANO_LAB_SEPARATION_PYTHON (un envoltorio que descarta el primer
argumento, la ruta de separate.py). Variables: FAKE_SEPARATOR_<PIANO|VOCALS|DRUMS>_DBFS, nivel de esa pista;
FAKE_SEPARATOR_FAIL, un código de error que se informa en lugar de separar."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import soundfile

from piano_lab.errors import CodedError, run_cli
from piano_lab.progress import PlannedStep, ProgressReporter
from piano_lab.stems import (
    SKIP_SILENT_DRUMS, SKIP_SILENT_VOCALS, STEMS_FROM_DRUMS, STEMS_FROM_MIX, STEMS_FROM_VOCALS, StemEntry,
    StemsManifest, is_stem_audible, read_manifest, write_manifest,
)

SAMPLE_RATE = 44100
SECONDS = 1.0
BLOCKS = 3
MIX_GROUP = "separate-stems"
REFINE_GROUP = "refine-stems"
MIX_PLAN = (PlannedStep("check-memory", 1, MIX_GROUP), PlannedStep("separate-mix", 8, MIX_GROUP),
            PlannedStep("write-stems", 1, MIX_GROUP))
REFINE_PLAN = (PlannedStep("check-memory", 1, REFINE_GROUP), PlannedStep("separate-vocals", 10, REFINE_GROUP),
               PlannedStep("separate-drums", 5, REFINE_GROUP), PlannedStep("write-stems", 1, REFINE_GROUP))
# Pasos de refine: paso, modelo, pista que separa, pistas que da, motivo si se salta.
REFINE_MODELS = (("separate-vocals", "fake-karaoke.ckpt", "vocals", STEMS_FROM_VOCALS, SKIP_SILENT_VOCALS),
                 ("separate-drums", "fake-drumsep.ckpt", "drums", STEMS_FROM_DRUMS, SKIP_SILENT_DRUMS))


def write_tone(path: Path, level_dbfs: float) -> None:
    amplitude = 10 ** (level_dbfs / 20) * 2 ** 0.5
    time_axis = np.arange(int(SAMPLE_RATE * SECONDS)) / SAMPLE_RATE
    soundfile.write(str(path), amplitude * np.sin(2 * np.pi * 440 * time_axis), SAMPLE_RATE, format="FLAC")


def check_memory(reporter: ProgressReporter) -> None:
    with reporter.step("check-memory"):
        failure = os.environ.get("FAKE_SEPARATOR_FAIL")
        if failure:
            raise CodedError(failure, "memoria simulada", free_mb=1000, needed_mb=5000)


def level_of(name: str) -> float:
    """Nivel de cada pista: el de la variable FAKE_SEPARATOR_<PISTA>_DBFS (piano, vocals, drums) o -30."""
    return float(os.environ.get(f"FAKE_SEPARATOR_{name.upper()}_DBFS", "-28" if name == "piano" else "-30"))


def run_mix(stems_dir: Path) -> int:
    reporter = ProgressReporter()
    reporter.plan(MIX_PLAN)
    check_memory(reporter)
    stems_dir.mkdir(parents=True, exist_ok=True)
    with reporter.step("separate-mix"):
        for block in range(1, BLOCKS + 1):
            reporter.update("separate-mix", block, BLOCKS, "blocks")
    with reporter.step("write-stems"):
        manifest = StemsManifest(SAMPLE_RATE, models={"fake.ckpt": ",".join(STEMS_FROM_MIX)})
        for name in STEMS_FROM_MIX:
            write_tone(stems_dir / f"{name}.flac", level_of(name))
            manifest.stems.append(StemEntry(name, f"{name}.flac", "fake.ckpt", level_of(name)))
        write_manifest(stems_dir / "stems.json", manifest)
    return 0


def run_refine(stems_dir: Path) -> int:
    reporter = ProgressReporter()
    reporter.plan(REFINE_PLAN)
    check_memory(reporter)
    manifest = read_manifest(stems_dir / "stems.json")
    manifest.skipped_models = {}
    for step, model, source, names, reason in REFINE_MODELS:
        if not is_stem_audible(manifest, source):
            manifest.skipped_models[model] = reason
            reporter.skip(step)
            continue
        with reporter.step(step):
            manifest.models[model] = ",".join(names)
            manifest.stems = [stem for stem in manifest.stems if stem.name not in names]
            for name in names:
                write_tone(stems_dir / f"{name}.flac", -35.0)
                manifest.stems.append(StemEntry(name, f"{name}.flac", model, -35.0))
    with reporter.step("write-stems"):
        manifest.is_refined_marked = True
        write_manifest(stems_dir / "stems.json", manifest)
    return 0


def main() -> int:
    command, *arguments = sys.argv[1:]
    if command == "mix":
        return run_mix(Path(arguments[1]))
    assert command == "refine"
    return run_refine(Path(arguments[0]))


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
