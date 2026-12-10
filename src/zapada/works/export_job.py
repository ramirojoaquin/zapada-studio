"""The `export-work` job (COMP-20 and COMP-30): MIDI of every part, DAWproject or `.zapada` package of a work, as a
subprocess of the job queue (the audio of a package weighs hundreds of MB).

    python -m zapada export-work <carpeta-obra> --format midi|daw|package --output <archivo> [--no-audio]
"""
from __future__ import annotations

import argparse
import logging
import signal
import sys
from pathlib import Path

from zapada.errors import CodedError
from zapada.progress import PlannedStep, ProgressReporter
from zapada.works.daw_project import export_dawproject
from zapada.works.midi_export import export_work_midi
from zapada.works.package import export_package
from zapada.works.stages import EXPORT_WORK_STAGE

logger = logging.getLogger(__name__)

STAGE_ID = EXPORT_WORK_STAGE
FORMAT_MIDI = "midi"
FORMAT_DAW = "daw"
FORMAT_PACKAGE = "package"
FORMATS = (FORMAT_MIDI, FORMAT_DAW, FORMAT_PACKAGE)
STEP_BY_FORMAT = {FORMAT_MIDI: "write-midi", FORMAT_DAW: "write-dawproject", FORMAT_PACKAGE: "write-package"}


class ExportWorkCancelled(Exception):
    """The queue cancelled the job (SIGTERM): raised so the writers remove their temporary from the chosen folder."""


def _raise_cancelled(_signal_number, _frame) -> None:
    raise ExportWorkCancelled()


def export_work(work_root: Path, export_format: str, output: Path, include_audio: bool = True) -> None:
    if export_format == FORMAT_MIDI:
        export_work_midi(work_root, output)
    elif export_format == FORMAT_DAW:
        export_dawproject(work_root, output, include_stems=include_audio)
    else:
        export_package(work_root, output, include_audio)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zapada-studio export-work", description=__doc__)
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--format", dest="export_format", choices=FORMATS, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--no-audio", action="store_true", help="without the audio nor the separated tracks")
    return parser


def main(arguments: list[str] | None = None) -> int:
    parsed = build_parser().parse_args(arguments)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _raise_cancelled)
    step = STEP_BY_FORMAT[parsed.export_format]
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(step, 1)])
    try:
        with reporter.step(step):
            export_work(parsed.work_dir, parsed.export_format, parsed.output, not parsed.no_audio)
    except ExportWorkCancelled:
        logger.info("Export cancelled: %s", parsed.output)
        return 1
    except CodedError as error:
        logger.error("Could not export %s: %s", parsed.output, error.info)
        return 1
    logger.info("Exported: %s", parsed.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
