"""Changes the tempo of an already imported score work: rewrites the MIDI and notes.json from its MusicXML (without
reading the image again) and leaves the tempo in the report score/<source>.report.json. The audio is rendered again
by zapada.score.set_tempo, which calls this command."""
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
    """Returns the notes source of the work (omr or notation), whose files were left at the new tempo."""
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
    parser = argparse.ArgumentParser(prog="set-tempo", description="Changes the tempo of a score work")
    parser.add_argument("work", type=Path, help="Work folder")
    parser.add_argument("bpm", type=float, help="Quarter notes per minute")
    arguments = parser.parse_args()
    reporter = ProgressReporter()
    source = set_tempo(arguments.work.resolve(), arguments.bpm, reporter)
    print(f"Tempo of {source}: {arguments.bpm:g} quarter notes per minute", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(main))
