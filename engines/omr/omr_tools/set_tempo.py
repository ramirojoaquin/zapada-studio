"""Cambia el tempo de una obra de partitura ya importada: reescribe el MIDI y notes.json desde su MusicXML (sin volver a
leer la imagen) y deja el tempo en el informe score/<fuente>.report.json. El audio lo vuelve a renderizar
zapada.score.set_tempo, que llama a este comando."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from omr_tools.paths import resolve_omr_outputs
from omr_tools.pdf2midi import write_midi_and_notes
from zapada.errors import CodedError, run_cli
from zapada.progress import ProgressReporter
from zapada.score.score_report import MAX_TEMPO_BPM, MIN_TEMPO_BPM, read_report, report_path, write_report
from zapada.works.pipeline import imported_score_source
from zapada.works.work import WorkPaths


def set_tempo(work_root: Path, bpm: float, reporter: ProgressReporter) -> str:
    """Devuelve la fuente de notas de la obra (omr o notation), cuyos archivos quedaron al nuevo tempo."""
    if not MIN_TEMPO_BPM <= bpm <= MAX_TEMPO_BPM:
        raise CodedError("tempo-out-of-range", minimum=MIN_TEMPO_BPM, maximum=MAX_TEMPO_BPM)
    paths = WorkPaths(work_root)
    source = imported_score_source(paths)
    outputs = resolve_omr_outputs(paths.transcription_dir, source, is_work_folder=True)
    if not outputs.musicxml.is_file():
        raise CodedError("score-musicxml-missing", path=str(outputs.musicxml))
    with reporter.step("write-midi"):
        summary = write_midi_and_notes(outputs.musicxml, outputs, source, tempo_override=bpm)
    report = read_report(report_path(outputs.musicxml))
    write_report(report_path(outputs.musicxml), {**report, "tempo": summary["tempo"].to_report()})
    return source


def main() -> int:
    parser = argparse.ArgumentParser(prog="set-tempo", description="Cambia el tempo de una obra de partitura")
    parser.add_argument("work", type=Path, help="Carpeta de la obra")
    parser.add_argument("bpm", type=float, help="Negras por minuto")
    arguments = parser.parse_args()
    reporter = ProgressReporter()
    source = set_tempo(arguments.work.resolve(), arguments.bpm, reporter)
    print(f"Tempo de {source}: {arguments.bpm:g} negras por minuto", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(main))
