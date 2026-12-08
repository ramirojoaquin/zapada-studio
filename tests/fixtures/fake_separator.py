"""Separador de mentira para probar la etapa de separación sin modelos ni GPU: habla el mismo protocolo que
engines/separation/separate.py y deja las mismas pistas y el mismo manifiesto, con tonos en lugar de música.

Lo invoca zapada.runtime.engines a través de ZAPADA_ENGINE_PYTHON (un envoltorio que descarta el primer
argumento, la ruta de separate.py). Variables: FAKE_SEPARATOR_<PIANO|VOCALS|DRUMS>_DBFS, nivel de esa pista;
FAKE_SEPARATOR_FAIL, un código de error que se informa en lugar de separar."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import soundfile

from zapada.errors import CodedError, run_cli
from zapada.progress import PlannedStep, ProgressReporter
from zapada.separation import curation
from zapada.separation.stems import (
    OTHERS_STEM,
    SKIP_SILENT_DRUMS,
    SKIP_SILENT_VOCALS,
    STEMS_FROM_DRUMS,
    STEMS_FROM_MIX,
    STEMS_FROM_VOCALS,
    StemEntry,
    StemsManifest,
    is_stem_audible,
    read_manifest,
    write_manifest,
)

SAMPLE_RATE = 44100
SECONDS = 1.0
BLOCKS = 3
MIX_GROUP = "separate-stems"
MIX_PLAN = (PlannedStep("download-model", 2, MIX_GROUP), PlannedStep("check-memory", 1, MIX_GROUP),
            PlannedStep("separate-mix", 8, MIX_GROUP), PlannedStep("write-stems", 1, MIX_GROUP))
OTHERS_GROUP = "separate-others"
OTHERS_PLAN = (PlannedStep("download-model", 2, OTHERS_GROUP), PlannedStep("check-memory", 1, OTHERS_GROUP),
               PlannedStep("separate-others", 20, OTHERS_GROUP), PlannedStep("write-curation", 1, OTHERS_GROUP))
# Separaciones de una pista madre (comandos vocals y drums): etapa, modelo, pistas que da, motivo si se salta.
SPLIT_MODELS = {"vocals": ("separate-vocals", "fake-karaoke.ckpt", STEMS_FROM_VOCALS, SKIP_SILENT_VOCALS),
                "drums": ("separate-drums", "fake-drumsep.ckpt", STEMS_FROM_DRUMS, SKIP_SILENT_DRUMS)}


def split_plan(stage: str) -> tuple[PlannedStep, ...]:
    return (PlannedStep("download-model", 2, stage), PlannedStep("check-memory", 1, stage),
            PlannedStep(stage, 10, stage), PlannedStep("write-stems", 1, stage))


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
    reporter.skip("download-model")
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


def run_split(stems_dir: Path, source: str) -> int:
    stage, model, names, reason = SPLIT_MODELS[source]
    reporter = ProgressReporter()
    reporter.plan(split_plan(stage))
    reporter.subject(stage, "tracks", names)
    reporter.skip("download-model")
    check_memory(reporter)
    manifest = read_manifest(stems_dir / "stems.json")
    manifest.stems = [stem for stem in manifest.stems if stem.name not in names]
    if is_stem_audible(manifest, source):
        with reporter.step(stage):
            manifest.skipped_models.pop(model, None)
            manifest.models[model] = ",".join(names)
            for name in names:
                write_tone(stems_dir / f"{name}.flac", -35.0)
                manifest.stems.append(StemEntry(name, f"{name}.flac", model, -35.0))
    else:
        manifest.skipped_models[model] = reason
        reporter.skip(stage)
    with reporter.step("write-stems"):
        manifest.mark_split(source)
        write_manifest(stems_dir / "stems.json", manifest)
    return 0


def run_others(stems_dir: Path) -> int:
    """Curación de mentira: si "otros" está en silencio no escribe nada (la etapa no aplica); si no, deja un
    curation.json vacío de unidades con la versión 2."""
    reporter = ProgressReporter()
    reporter.plan(OTHERS_PLAN)
    manifest = read_manifest(stems_dir / "stems.json")
    if not is_stem_audible(manifest, OTHERS_STEM):
        for planned in OTHERS_PLAN:
            reporter.skip(planned.id)
        return 0
    reporter.skip("download-model")
    check_memory(reporter)
    with reporter.step("separate-others"):
        reporter.update("separate-others", 1, 1, "blocks")
    with reporter.step("write-curation"):
        curation.write_curation_manifest(stems_dir / curation.CURATION_FILE_NAME,
                                         {"units": [], "discarded": [], "folds": [], "questions": []})
    return 0


def main() -> int:
    command, *arguments = sys.argv[1:]
    if command == "mix":
        return run_mix(Path(arguments[1]))
    if command == "others":
        return run_others(Path(arguments[0]))
    return run_split(Path(arguments[0]), command)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
