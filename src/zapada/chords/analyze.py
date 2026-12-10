"""Acordes desde el audio: NNLS Chroma y Chordino sobre audio.wav, escritos en analysis/chords.json.

Corre como trabajo de la cola (zapada-studio chords <carpeta-obra>). Solo necesita audio.wav y la CPU. Contrato en
docs/formats.md.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import soundfile

from zapada.chords.chordino import estimate_chords
from zapada.chords.document import ChordsDocument, build_chords_document, write_chords_file
from zapada.chords.nnls_chroma import compute_nnls_chroma
from zapada.errors import CodedError, run_cli
from zapada.progress import PlannedStep, ProgressReporter
from zapada.works.stages import CHORDS_STAGE
from zapada.works.work import WorkPaths

GROUP = CHORDS_STAGE
PLAN = (PlannedStep("read-audio", 1, GROUP), PlannedStep("chroma", 8, GROUP), PlannedStep("chords", 1, GROUP))


def analyze_chords(audio_file: Path, reporter: ProgressReporter) -> ChordsDocument:
    """Los acordes de un audio: lectura, cromagrama NNLS y Viterbi de Chordino."""
    reporter.plan(PLAN)
    with reporter.step("read-audio"):
        try:
            samples, sample_rate = soundfile.read(str(audio_file), dtype="float32", always_2d=True)
        except (OSError, soundfile.LibsndfileError) as error:
            raise CodedError("chords-failed", f"no se pudo leer {audio_file.name}: {error}") from error
    duration = len(samples) / sample_rate
    with reporter.step("chroma"):
        chroma = compute_nnls_chroma(samples, sample_rate)
    with reporter.step("chords"):
        return build_chords_document(estimate_chords(chroma, duration), chroma)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chords", description="Acordes de una obra desde su audio")
    parser.add_argument("work_dir", type=Path, help="carpeta de la obra")
    options = parser.parse_args(arguments)
    paths = WorkPaths(options.work_dir.expanduser().resolve())
    started = time.perf_counter()
    document = analyze_chords(paths.audio_file, ProgressReporter())
    write_chords_file(paths.chords_file, document)
    print(f"Acordes: {len(document.chords)} tramos, tonalidad {document.key}, afinación {document.tuning_hz:.1f} Hz, "
          f"{time.perf_counter() - started:.1f} s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
