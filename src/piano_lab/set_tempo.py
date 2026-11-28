"""Cambia el tempo de una obra de partitura: el motor OMR reescribe el MIDI y notes.json desde el MusicXML y acá se vuelve
a renderizar el audio.wav. Corre como trabajo de la cola (./run.sh set-tempo <carpeta-obra> <negras-por-minuto>)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from piano_lab.errors import CodedError
from piano_lab.fetch import GROUP_READ_SCORE, SCORE_ENGINE, render_midi_audio, run_engine_command
from piano_lab.pipeline import imported_score_source
from piano_lab.progress import PlannedStep, ProgressReporter
from piano_lab.work import WorkPaths

SET_TEMPO_ENGINE = SCORE_ENGINE.with_name("set-tempo.sh")
SET_TEMPO_PLAN = (PlannedStep("write-midi", 2, GROUP_READ_SCORE), PlannedStep("render-midi", 10))


def set_score_tempo(work_root: Path, bpm: float, reporter: ProgressReporter | None = None) -> None:
    reporter = reporter or ProgressReporter()
    paths = WorkPaths(work_root.expanduser().resolve())
    reporter.plan(SET_TEMPO_PLAN)
    run_engine_command([str(SET_TEMPO_ENGINE), str(paths.root), str(bpm)], reporter)
    render_midi_audio(paths, True, reporter, imported_score_source(paths))


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="set-tempo", description="Cambia el tempo de una obra de partitura")
    parser.add_argument("work", type=Path, help="Carpeta de la obra")
    parser.add_argument("bpm", type=float, help="Negras por minuto")
    parsed = parser.parse_args(arguments)
    try:
        set_score_tempo(parsed.work, parsed.bpm)
    except CodedError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
