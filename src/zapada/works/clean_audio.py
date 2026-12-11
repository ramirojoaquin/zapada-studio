"""`clean-audio` step (COMP-21): cleans the work's original audio without AI (50 or 60 Hz mains hum with its harmonics,
background noise and clicks) and writes it separately, in `Transcription/audio-clean.flac`, with what was measured in
`Transcription/audio-clean.json`. It never touches `audio.wav`: the original always stays and the cleaning is discarded
by deleting the 2 new files. Contract in docs/formats.md ("Audio cleanup").

It runs on request and is not part of "Complete missing steps".

Usage: python -m zapada.works.clean_audio <work-folder> [--no-hum] [--no-noise] [--no-clicks] [--mains 50|60]
    [--amount 0-1]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path

from zapada.audio.clean_audio import DEFAULT_NOISE_REDUCTION, CleanOptions, CleanReport, clean_audio
from zapada.errors import CodedError
from zapada.files import atomic_destination, write_json_atomically
from zapada.progress import PlannedStep, ProgressReporter, run_cancellable_job
from zapada.works.stages import CLEAN_AUDIO_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

CLEAN_STEP = CLEAN_AUDIO_STAGE
REPORT_VERSION = 1
MAINS_CHOICES = (50.0, 60.0)


def has_clean_audio(paths: WorkPaths) -> bool:
    return paths.clean_audio_file.is_file()


def discard_clean_audio(paths: WorkPaths) -> bool:
    """Deletes the clean audio and its report (the original is not touched); says whether there was anything."""
    found = False
    for path in (paths.clean_audio_file, paths.clean_audio_report_file):
        if path.is_file():
            path.unlink()
            found = True
    return found


def read_clean_report(paths: WorkPaths) -> dict | None:
    """The report of the last cleaning, or None if there is none or it cannot be read."""
    try:
        return json.loads(paths.clean_audio_report_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def report_payload(options: CleanOptions, report: CleanReport, seconds: float) -> dict:
    return {"version": REPORT_VERSION, "source": "audio.wav", "seconds": round(seconds, 3),
            "options": {"hum": options.is_hum_removed, "noise": options.is_noise_reduced,
                        "clicks": options.are_clicks_removed, "mains_hz": options.mains_hz,
                        "noise_reduction": options.noise_reduction},
            "result": {key: round(value, 2) if isinstance(value, float) else value
                       for key, value in asdict(report).items()}}


def clean_work_audio(paths: WorkPaths, options: CleanOptions, reporter: ProgressReporter) -> CleanReport:
    """Cleans `audio.wav` and writes the result and its report. The file is built as a `.part` and renamed at the
    end."""
    import soundfile

    if not paths.audio_file.is_file():
        raise CodedError("clean-audio-no-audio", path=str(paths.audio_file))
    reporter.start(CLEAN_STEP)
    audio, rate = soundfile.read(str(paths.audio_file), dtype="float32", always_2d=True)
    seconds = len(audio) / rate
    reporter.update(CLEAN_STEP, 0.0, seconds, "seconds")
    cleaned, report = clean_audio(audio, rate, options,
                                  lambda fraction: reporter.update(CLEAN_STEP, fraction * seconds, seconds, "seconds"))
    target = paths.clean_audio_file
    try:
        with atomic_destination(target) as partial:
            soundfile.write(str(partial), cleaned, rate, subtype="PCM_24", format="FLAC")
        write_json_atomically(paths.clean_audio_report_file, report_payload(options, report, seconds))
    except OSError as error:
        raise CodedError("clean-audio-write-failed", str(error), path=str(target)) from error
    reporter.done(CLEAN_STEP)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=CLEAN_AUDIO_STAGE,
                                     description="Cleans the original audio without AI into a separate file")
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--no-hum", action="store_true", help="does not remove the mains hum")
    parser.add_argument("--no-noise", action="store_true", help="does not lower the background noise")
    parser.add_argument("--no-clicks", action="store_true", help="does not remove the clicks")
    parser.add_argument("--mains", type=float, choices=MAINS_CHOICES, default=0.0,
                        help="mains frequency; detected without it")
    parser.add_argument("--amount", type=float, default=DEFAULT_NOISE_REDUCTION,
                        help="how much noise to lower, from 0 to 1")
    return parser


def options_from_arguments(arguments: list[str] | None = None) -> tuple[Path, CleanOptions]:
    parsed = build_parser().parse_args(arguments)
    if not 0.0 <= parsed.amount <= 1.0:
        build_parser().error("--amount goes from 0 to 1")
    return parsed.work_root, CleanOptions(
        is_hum_removed=not parsed.no_hum, is_noise_reduced=not parsed.no_noise, are_clicks_removed=not parsed.no_clicks,
        mains_hz=parsed.mains, noise_reduction=parsed.amount)


def build_arguments(options: CleanOptions, work_root: Path) -> list[str]:
    """CLI arguments to queue the cleaning (the inverse of `options_from_arguments`)."""
    arguments = [CLEAN_AUDIO_STAGE, str(work_root), "--amount", repr(float(options.noise_reduction))]
    if not options.is_hum_removed:
        arguments.append("--no-hum")
    if not options.is_noise_reduced:
        arguments.append("--no-noise")
    if not options.are_clicks_removed:
        arguments.append("--no-clicks")
    if options.mains_hz:
        arguments += ["--mains", f"{options.mains_hz:g}"]
    return arguments


def main(arguments: list[str] | None = None) -> int:
    work_root, options = options_from_arguments(arguments)
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(CLEAN_STEP)])

    def clean() -> None:
        report = clean_work_audio(WorkPaths(work_root.expanduser().resolve()), options, reporter)
        logger.info("Audio cleaned: hum %s Hz, %d clicks", report.hum_hz, report.clicks_removed)

    return run_cancellable_job(clean, reporter, lambda: CLEAN_STEP, f"the audio cleaning of {work_root}")


if __name__ == "__main__":
    sys.exit(main())
