"""transcribe-tracks stage: the notes of all the tracks with sound, after all the separation.

`zapada-studio transcribe-tracks <work> [--redo]` transcribes each part the Part menu lists (zapada.works.parts) and can
be transcribed: the piano with Transkun (its usual notes, `piano-stem.notes.json`, the ones the score reads), the drums
by hits over their 6 pieces and the rest with its family's engine (track_notes.ENGINE_BY_FAMILY), each with the sheet of
Part.instrument. The curated units of Others replace the `other` track (they already cover it); without curation, the
whole `other` is transcribed. A work of a solo instrument (parts.solo_part) transcribes only that part, from the
original mix: the piano with transcribe-audio (`audio.notes.json`), any other with transcribe-track over audio.wav.

Each part is a plan group (`track:<part>`) with its usual steps prefixed by the part (`bass:transcribe`), and reports
with a `subject` event which instrument it reads and with which engine. The parts with Transkun (GPU) go one at a time
in this thread; the CPU ones (SwiftF0, Basic Pitch, hits) run in parallel in CPU_PARALLEL_PARTS threads. Without
--redo, a part that already has notes is skipped. If a part fails, the others continue and the job exits with an error
at the end (the score waits for the notes of all).
"""
from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError, ErrorInfo, run_cli
from zapada.progress import PlannedStep, ProgressReporter, parse_line
from zapada.runtime import engines
from zapada.runtime.processes import hidden_window_options
from zapada.separation.stems import PIANO_STEM
from zapada.transcription.track_notes import (
    DRUM_HITS,
    TRANSKUN,
    track_midi_file,
    track_notes_file,
    transcription_engine,
)
from zapada.transcription.track_transcription import build_plan, find_instrument, transcribe_track
from zapada.works.parts import MIX_PART, Part, available_parts, sounding_parts
from zapada.works.stages import PIANO_STEM_TRANSCRIPTION_STAGE, TRACKS_TRANSCRIPTION_STAGE, TRANSCRIBE_AUDIO_STAGE
from zapada.works.work import MIX_NOTES_SOURCE, PIANO_STEM_SOURCE, WorkPaths

logger = logging.getLogger(__name__)

GROUP_PREFIX = "track:"
STEP_SEPARATOR = ":"
# The piano's steps are those of engines/transkun/transcribe_audio.py, plus the write-midi that the CLI reports
# (zapada.runtime.engines.run_transkun).
PIANO_STEPS = (("load-model", 2), ("read-audio", 1), ("transcribe", 30), ("write-notes", 1), ("write-midi", 1))
# CPU parts at once. Measured in docs/app.md ("Transcribing the notes"): each CPU engine already uses several cores. The
# queue (automatic mode) changes it with ZAPADA_TRACK_PARTS according to the free cores and RAM (resource_budget).
CPU_PARALLEL_PARTS = 3
PARTS_ENV = "ZAPADA_TRACK_PARTS"
ENGINE_DETAIL_LINES = 20


@dataclass(frozen=True)
class TrackJob:
    """A part to transcribe: the Part menu's and the engine that reads it."""

    part: Part
    engine: str

    @property
    def key(self) -> str:
        return self.part.track

    @property
    def is_piano(self) -> bool:
        return self.part.track == PIANO_STEM

    @property
    def piano_stage(self) -> str:
        """The stage that transcribes the piano: Transkun over the mix for a solo piano, over its track otherwise."""
        return TRANSCRIBE_AUDIO_STAGE if self.part.is_solo else PIANO_STEM_TRANSCRIPTION_STAGE

    @property
    def piano_source(self) -> str:
        return MIX_NOTES_SOURCE if self.part.is_solo else PIANO_STEM_SOURCE

    @property
    def is_gpu(self) -> bool:
        return self.engine == TRANSKUN


class PartReporter(ProgressReporter):
    """A part's events, with their steps prefixed by the part (`bass:transcribe`). Each part's plan already went out
    in the joint plan, so its own is discarded. It writes through the job's reporter and shares its lock: parts
    running in parallel do not mix lines."""

    def __init__(self, parent: ProgressReporter, key: str) -> None:
        super().__init__(parent.stream, parent.clock)
        self.parent = parent
        self.key = key

    def _write(self, event: dict) -> None:
        if event["event"] == "plan":
            return
        if "step" in event:
            event = {**event, "step": part_step(self.key, event["step"])}
        self.parent._write(event)


def part_step(key: str, step: str) -> str:
    return f"{key}{STEP_SEPARATOR}{step}"


def part_group(key: str) -> str:
    return f"{GROUP_PREFIX}{key}"


def part_engine(part: Part) -> str | None:
    """The part's engine: Transkun for the piano, hits for the drums, the family's for the rest; None if its sheet
    cannot be transcribed or does not exist."""
    if part.track == PIANO_STEM:
        return TRANSKUN
    try:
        return transcription_engine(find_instrument(part.instrument))
    except CodedError as error:
        logger.warning("The part %s is not transcribed: %s", part.track, error)
        return None


def select_jobs(work_root: Path) -> list[TrackJob]:
    """The parts the step transcribes, in the order of the Part menu; in a work of a solo instrument, only that one.
    Without separation there are none (the mix belongs to transcribe-audio). The tracks the person recorded are not
    the work's: they are transcribed on request only (sounding_parts leaves them out)."""
    parts = available_parts(work_root)
    if parts and parts[0].track == MIX_PART:
        return []
    solo = [part for part in parts if part.is_solo]
    jobs = []
    for part in solo or sounding_parts(parts):
        engine = part_engine(part)
        if engine is not None:
            jobs.append(TrackJob(part, engine))
    return jobs


def select_jobs_or_none(paths: WorkPaths) -> list[TrackJob]:
    """Like select_jobs, but with a broken tracks.json or curation.json there are no parts (the state of the step
    must not break the window; the job, when it runs, does fail with the error)."""
    try:
        return select_jobs(paths.root)
    except CodedError as error:
        logger.warning("Cannot list the parts of %s: %s", paths.root, error)
        return []


def job_notes_file(paths: WorkPaths, job: TrackJob) -> Path:
    return paths.notes_file(job.piano_source) if job.is_piano else track_notes_file(paths, job.key)


def job_midi_file(paths: WorkPaths, job: TrackJob) -> Path:
    return paths.midi_file(job.piano_source) if job.is_piano else track_midi_file(paths, job.key)


def expected_notes_files(paths: WorkPaths) -> list[Path]:
    """The notes the step leaves, one per part: the step is done when all of them exist."""
    return [job_notes_file(paths, job) for job in select_jobs_or_none(paths)]


def expected_midi_files(paths: WorkPaths) -> list[Path]:
    return [job_midi_file(paths, job) for job in select_jobs_or_none(paths)]


def job_steps(job: TrackJob) -> list[tuple[str, float]]:
    if job.is_piano:
        return list(PIANO_STEPS)
    return [(step.id, step.weight) for step in build_plan(job.engine == DRUM_HITS)]


def build_combined_plan(jobs: list[TrackJob]) -> list[PlannedStep]:
    return [PlannedStep(part_step(job.key, step), weight, part_group(job.key))
            for job in jobs for step, weight in job_steps(job)]


def run_piano(work_root: Path, stage: str, reporter: ProgressReporter) -> None:
    """The piano's notes with the runner of `stage` (transcribe-piano-stem over the separated piano, transcribe-audio
    over the mix of a solo piano), forwarding its events."""
    current_step, has_failed = PIANO_STEPS[0][0], False
    last_lines: deque[str] = deque(maxlen=ENGINE_DETAIL_LINES)
    with subprocess.Popen(engines.cli_command(stage, str(work_root)), stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, env=os.environ.copy(),
                          **hidden_window_options()) as engine:
        for line in engine.stdout:
            event = parse_line(line)
            if event is None:
                sys.stdout.write(line)
                last_lines.append(line.rstrip())
                continue
            reporter.forward(event)
            if event.get("event") == "start":
                current_step = event["step"]
            has_failed = has_failed or event.get("event") == "fail"
    if engine.returncode != 0:
        if not has_failed:
            reporter.fail(current_step, CodedError("pitch-engine-failed", "\n".join(last_lines),
                                                   exit_code=engine.returncode).info)
        raise CodedError("pitch-engine-failed", exit_code=engine.returncode)


def transcribe_job(work_root: Path, job: TrackJob, reporter: ProgressReporter) -> None:
    part_reporter = PartReporter(reporter, job.key)
    if job.is_piano:
        run_piano(work_root, job.piano_stage, part_reporter)
    else:
        transcribe_track(work_root, job.key, job.part.instrument, part_reporter,
                         instrument_choice=job.part.instrument_choice)


def run_job(work_root: Path, job: TrackJob, reporter: ProgressReporter) -> str:
    """Transcribes a part; returns empty if it went well or the error (already reported as its step's fail)."""
    try:
        transcribe_job(work_root, job, reporter)
    except CodedError as error:
        return str(error)
    except Exception as error:
        logger.exception("The transcription of the part %s failed", job.key)
        reporter.fail(part_step(job.key, job_steps(job)[0][0]), ErrorInfo.from_process_exception(error))
        return str(error)
    return ""


def transcribe_tracks(work_root: Path, reporter: ProgressReporter, is_redo: bool = False,
                      cpu_parallel_parts: int = CPU_PARALLEL_PARTS) -> dict[str, str]:
    """Transcribes all the parts and returns the errors per part (empty if all went well)."""
    paths = WorkPaths(Path(work_root))
    jobs = select_jobs(paths.root)
    reporter.plan(build_combined_plan(jobs))
    pending = []
    for job in jobs:
        reporter.subject(part_step(job.key, job_steps(job)[0][0]), "instrument", [job.part.instrument],
                         engine=job.engine)
        if not is_redo and job_notes_file(paths, job).is_file():
            for step, _ in job_steps(job):
                reporter.skip(part_step(job.key, step))
            continue
        pending.append(job)
    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=max(1, cpu_parallel_parts)) as pool:
        futures = {job.key: pool.submit(run_job, paths.root, job, reporter) for job in pending if not job.is_gpu}
        for job in pending:
            if job.is_gpu:
                errors[job.key] = run_job(paths.root, job, reporter)
        for key, future in futures.items():
            errors[key] = future.result()
    return {key: error for key, error in errors.items() if error}


def parts_from_environment() -> int:
    """CPU parts at once: those the queue requests in ZAPADA_TRACK_PARTS, or CPU_PARALLEL_PARTS if it says nothing."""
    value = os.environ.get(PARTS_ENV, "")
    return int(value) if value.isdigit() and int(value) > 0 else CPU_PARALLEL_PARTS


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=TRACKS_TRANSCRIPTION_STAGE,
                                     description="Transcribes the notes of every separated track")
    parser.add_argument("work", type=Path, help="work folder")
    parser.add_argument("--redo", action="store_true", help="transcribes again the parts that already have notes")
    options = parser.parse_args(arguments)
    errors = transcribe_tracks(options.work, ProgressReporter(), options.redo, parts_from_environment())
    for key, error in errors.items():
        logger.error("The part %s failed: %s", key, error)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(run_cli(lambda: main(sys.argv[1:])))
