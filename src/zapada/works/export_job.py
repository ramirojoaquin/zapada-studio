"""The `export-work` job: MIDI of the parts or `.zapada` package of a work, as a
subprocess of the job queue (the audio of a package weighs hundreds of MB).

    python -m zapada export-work <work-folder> --format midi|package --output <file> [--no-audio] [--track <part>]...
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from zapada.errors import ErrorInfo
from zapada.progress import PlannedStep, ProgressReporter, run_cancellable_job
from zapada.works.audio_export import parse_track_name
from zapada.works.midi_export import export_work_midi
from zapada.works.package import export_package

logger = logging.getLogger(__name__)

FORMAT_MIDI = "midi"
FORMAT_PACKAGE = "package"
FORMATS = (FORMAT_MIDI, FORMAT_PACKAGE)
STEP_BY_FORMAT = {FORMAT_MIDI: "write-midi", FORMAT_PACKAGE: "write-package"}


def export_work(work_root: Path, export_format: str, output: Path, include_audio: bool = True,
                part_names: dict[str, str] | None = None, tracks: list[str] | None = None) -> None:
    if export_format == FORMAT_MIDI:
        export_work_midi(work_root, output, part_names, tracks)
    else:
        export_package(work_root, output, include_audio)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zapada-studio export-work", description=__doc__)
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--format", dest="export_format", choices=FORMATS, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--no-audio", action="store_true", help="without the audio nor the separated tracks")
    parser.add_argument("--part-name", action="append", default=[], type=parse_track_name,
                        help="track=name: the name of a part's MIDI track")
    parser.add_argument("--track", action="append", default=None,
                        help="a part to put in the MIDI (repeatable); without any, all the parts with notes")
    return parser


def main(arguments: list[str] | None = None) -> int:
    parsed = build_parser().parse_args(arguments)
    step = STEP_BY_FORMAT[parsed.export_format]
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(step, 1)])

    def export() -> None:
        reporter.start(step)
        export_work(parsed.work_dir, parsed.export_format, parsed.output, not parsed.no_audio,
                    dict(parsed.part_name), parsed.track)
        reporter.done(step)
        logger.info("Exported: %s", parsed.output)

    return run_cancellable_job(export, reporter, lambda: step, f"the export to {parsed.output}",
                               lambda error: ErrorInfo("export-unwritable", {"path": str(parsed.output)}, str(error)))


if __name__ == "__main__":
    sys.exit(main())
