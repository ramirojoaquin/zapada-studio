"""transcribe-tracks stage: the notes of all the tracks with sound, each one as soon as its track is final.

`zapada-studio transcribe-tracks <work> [--redo]` transcribes each part the Part menu lists (zapada.works.parts) and can
be transcribed: the piano with Transkun (its usual notes, `piano-stem.notes.json`, the ones the score reads), the drums
by hits over their 6 pieces and the rest with its family's engines (track_notes.engine_candidates, the best one kept),
each with the sheet of Part.instrument. The curated units of Others replace the `other` track (they already cover it);
without curation, the whole `other` is transcribed. A work of a solo instrument (parts.solo_part) transcribes only that
part, from the original mix: the piano with transcribe-piano-stem over audio.wav (`--audio mix`, same notes file), any
other with transcribe-track over audio.wav.

A part is transcribed once the separation that gives its track is done (`part_separation_stage`): after the curation,
the bass, the guitar and the piano; after separate-vocals, the lead and backing vocals; after separate-drums, the drum
kit; after separate-others, its units. The app runs the step again as each separation ends
(pipeline.FOLLOW_UP_TRIGGERS); each run transcribes the parts that became ready and those whose audio is newer than
their notes, and skips the rest. A work of a solo instrument waits for every separation, which can still change which
part is the solo one.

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
from zapada.separation import stems
from zapada.separation.percussion_tracks import read_percussion_tracks_or_none
from zapada.transcription.engine_workers import EngineWorkers
from zapada.transcription.track_notes import (
    DRUM_HITS,
    HITS_MODES,
    PERCUSSION_HITS,
    TRANSKUN,
    read_current_tracks_manifest,
    read_tracks_manifest,
    track_midi_file,
    track_notes_file,
    transcription_engine,
)
from zapada.transcription.track_transcription import NoteEngine, build_plan, transcribe_track, transcription_profile
from zapada.works.parts import MIX_PART, Part, available_parts, is_piano_stem, mix_stem_of, sounding_parts
from zapada.works.pipeline import pending_separation_stages
from zapada.works.stages import (
    PIANO_STEM_TRANSCRIPTION_STAGE,
    SEPARATE_DRUMS_STAGE,
    SEPARATE_OTHERS_STAGE,
    SEPARATE_VOCALS_STAGE,
    TRACKS_TRANSCRIPTION_STAGE,
    Resource,
)
from zapada.works.work import PIANO_STEM_SOURCE, WorkPaths

logger = logging.getLogger(__name__)

GROUP_PREFIX = "track:"
STEP_SEPARATOR = ":"
# The piano's steps are those of engines/transkun/transcribe_audio.py, plus the write-midi that the CLI reports
# (zapada.runtime.engines.run_transkun_piano_stem).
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
        return is_piano_stem(self.part.track, self.part.suggested_instrument)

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
    """The part's engine: Transkun for the piano, hits for the drums, the prior of its instrument's candidates for the
    rest (`track_notes.engine_candidates`); None if its sheet cannot be transcribed or does not exist."""
    if is_piano_stem(part.track, part.suggested_instrument):
        return TRANSKUN
    try:
        return transcription_engine(transcription_profile(part.instrument))
    except CodedError as error:
        logger.warning("The part %s is not transcribed: %s", part.track, error)
        return None


def select_jobs(work_root: Path) -> list[TrackJob]:
    """The parts the step transcribes, in the order of the Part menu; in a work of a solo instrument, only that one.
    Without separation there are none (the mix only has the notes its file brought). The tracks the person recorded are
    not the work's: they are transcribed on request only (sounding_parts leaves them out)."""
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


def part_separation_stage(part: Part) -> str:
    """The separation after which the part's track is final, "" if it is final once curate-stems kept it: the vocals
    and their children wait for separate-vocals, the drums for separate-drums and "other" and its units for
    separate-others."""
    parent = mix_stem_of(part.track)
    if parent == stems.VOCALS_STEM:
        return SEPARATE_VOCALS_STAGE
    if parent == stems.DRUMS_STEM:
        return SEPARATE_DRUMS_STAGE
    if parent == stems.OTHERS_STEM:
        return SEPARATE_OTHERS_STAGE
    return ""


def select_ready_jobs(paths: WorkPaths) -> list[TrackJob]:
    """The parts whose track is already final (`part_separation_stage`), out of those `select_jobs` gives. A work of a
    solo instrument gives none while a separation is pending: it can still change which part is the solo one."""
    jobs = select_jobs(paths.root)
    pending = pending_separation_stages(paths)
    if any(job.part.is_solo for job in jobs) and pending:
        return []
    return [job for job in jobs if part_separation_stage(job.part) not in pending]


def job_audio_files(paths: WorkPaths, manifest: stems.StemsManifest | None, job: TrackJob) -> list[Path]:
    """The audio the part's notes are read from (zapada.transcription.track_transcription.check_track): the mix for
    the solo part, the unit's file, the 6 pieces for a drum kit, the kept DrumSep tracks and the drums for split
    percussion and the track's own file otherwise."""
    if job.part.is_solo:
        return [paths.audio_file]
    if job.part.unit is not None:
        return [paths.stems_dir / job.part.unit.file]
    if manifest is None:
        return []
    if job.engine == DRUM_HITS:
        names = (*stems.STEMS_FROM_DRUMS, *((job.key,) if job.key == stems.DRUMS_STEM else ()))
    elif job.engine == PERCUSSION_HITS and job.key == stems.DRUMS_STEM and (
            split := read_percussion_tracks_or_none(paths.percussion_tracks_file)):
        names = (*split, job.key)
    else:
        names = (job.key,)
    entries = [manifest.entry(name) for name in names]
    return [paths.stems_dir / entry.file for entry in entries if entry is not None]


def newer_part_audio(paths: WorkPaths, manifest: stems.StemsManifest | None, job: TrackJob) -> Path | None:
    """An audio file of the part newer than its notes (its separation ran again); None if it has no notes or none
    is."""
    notes = job_notes_file(paths, job)
    if not notes.is_file():
        return None
    produced = notes.stat().st_mtime
    return next((audio for audio in job_audio_files(paths, manifest, job)
                 if audio.is_file() and audio.stat().st_mtime > produced), None)


def recorded_engine(entry: dict) -> str | None:
    """The engine the instrument a part was transcribed for calls for (its tracks.json entry): what the part's
    current engine is compared with. An instrument the catalog no longer has gives None."""
    try:
        return transcription_engine(transcription_profile(entry.get("instrument")))
    except CodedError as error:
        logger.warning("The recorded instrument of a part cannot be read: %s", error)
        return None


def has_other_engine(paths: WorkPaths, transcribed: dict, job: TrackJob) -> bool:
    """The part has notes, made for an instrument transcribed by another engine than its instrument now (the person
    renamed the track to an instrument of another kind, a flute to congas, or gave it its own name back): its notes
    have to be made again. The piano, always transcribed by Transkun, never is."""
    entry = transcribed.get(job.key)
    if job.is_piano or not isinstance(entry, dict) or not job_notes_file(paths, job).is_file():
        return False
    return recorded_engine(entry) not in (None, job.engine)


def is_part_outdated(paths: WorkPaths, manifest: stems.StemsManifest | None, transcribed: dict,
                     job: TrackJob) -> bool:
    """The part has notes, but some of its audio is newer or its instrument now calls for another engine."""
    return newer_part_audio(paths, manifest, job) is not None or has_other_engine(paths, transcribed, job)


def transcribed_entries(paths: WorkPaths) -> dict:
    """The tracks.json entries of the parts, by track; none when it cannot be read (the step fails with its error)."""
    try:
        return read_current_tracks_manifest(paths)["tracks"]
    except CodedError as error:
        logger.warning("Cannot read the transcribed parts of %s: %s", paths.root, error)
        return {}


def changed_part_inputs(paths: WorkPaths) -> tuple[Path | None, Path | None]:
    """What makes the notes of the parts outdated, read in one pass over the parts: the first audio file newer than
    the notes of the part read from it (each part is compared with its own track, so a separation that gives the
    tracks of some parts does not outdate the notes of the others), and the notes of the first part whose instrument
    now calls for another engine (`has_other_engine`). None for each that does not happen."""
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    jobs = select_jobs_or_none(paths)
    audio = next((newer for job in jobs if (newer := newer_part_audio(paths, manifest, job)) is not None), None)
    transcribed = transcribed_entries(paths)
    notes = next((job_notes_file(paths, job) for job in jobs if has_other_engine(paths, transcribed, job)), None)
    return audio, notes


def select_pending_jobs(paths: WorkPaths, is_redo: bool = False) -> list[TrackJob]:
    """The parts a run of the step now would transcribe: the ready ones without notes or with older notes (all the
    ready ones with `is_redo`). Raises CodedError if tracks.json or curation.json cannot be read."""
    jobs = select_ready_jobs(paths)
    if is_redo:
        return jobs
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    transcribed = transcribed_entries(paths)
    return [job for job in jobs
            if not job_notes_file(paths, job).is_file() or is_part_outdated(paths, manifest, transcribed, job)]


def has_parts_to_transcribe(paths: WorkPaths) -> bool:
    """Whether a run of the step now would transcribe something. A broken tracks.json or curation.json gives False
    (the step itself would fail with the error)."""
    try:
        return bool(select_pending_jobs(paths))
    except CodedError as error:
        logger.warning("Cannot list the parts of %s: %s", paths.root, error)
        return False


def parts_resource(paths: WorkPaths, is_redo: bool = False) -> Resource:
    """What a run of the step now competes for in the queue: the CPU when every part it would transcribe has a CPU
    engine (the drum kit after separate-drums, the units of "other" after separate-others), so it runs at low
    priority beside a separation that fills the GPU instead of waiting for its VRAM; the GPU when one of them has a GPU
    engine (`TrackJob.is_gpu`), when there is none or when the parts cannot be read (the stage's own resource)."""
    try:
        jobs = select_pending_jobs(paths, is_redo)
    except CodedError as error:
        logger.warning("Cannot list the parts of %s: %s", paths.root, error)
        return Resource.GPU
    if jobs and not any(job.is_gpu for job in jobs):
        return Resource.CPU
    return Resource.GPU


def job_notes_file(paths: WorkPaths, job: TrackJob) -> Path:
    return paths.notes_file(PIANO_STEM_SOURCE) if job.is_piano else track_notes_file(paths, job.key)


def job_midi_file(paths: WorkPaths, job: TrackJob) -> Path:
    return paths.midi_file(PIANO_STEM_SOURCE) if job.is_piano else track_midi_file(paths, job.key)


def expected_notes_files(paths: WorkPaths) -> list[Path]:
    """The notes the step leaves, one per part: the step is done when all of them exist."""
    return [job_notes_file(paths, job) for job in select_jobs_or_none(paths)]


def expected_midi_files(paths: WorkPaths) -> list[Path]:
    return [job_midi_file(paths, job) for job in select_jobs_or_none(paths)]


def job_steps(job: TrackJob) -> list[tuple[str, float]]:
    if job.is_piano:
        return list(PIANO_STEPS)
    return [(step.id, step.weight) for step in build_plan(job.engine if job.engine in HITS_MODES else None)]


def build_combined_plan(jobs: list[TrackJob]) -> list[PlannedStep]:
    return [PlannedStep(part_step(job.key, step), weight, part_group(job.key))
            for job in jobs for step, weight in job_steps(job)]


def run_piano(work_root: Path, is_solo: bool, reporter: ProgressReporter) -> None:
    """The piano's notes with transcribe-piano-stem (over the separated piano, or over the mix of a solo piano),
    forwarding its events."""
    current_step, has_failed = PIANO_STEPS[0][0], False
    last_lines: deque[str] = deque(maxlen=ENGINE_DETAIL_LINES)
    audio = engines.PIANO_AUDIO_MIX if is_solo else engines.PIANO_AUDIO_STEM
    command = engines.cli_command(PIANO_STEM_TRANSCRIPTION_STAGE, str(work_root), "--audio", audio)
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=os.environ.copy(),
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


def transcribe_job(work_root: Path, job: TrackJob, reporter: ProgressReporter, note_engine: NoteEngine) -> None:
    part_reporter = PartReporter(reporter, job.key)
    if job.is_piano:
        run_piano(work_root, job.part.is_solo, part_reporter)
    else:
        transcribe_track(work_root, job.key, job.part.instrument, part_reporter, note_engine=note_engine,
                         instrument_choice=job.part.instrument_choice)


def run_job(work_root: Path, job: TrackJob, reporter: ProgressReporter, note_engine: NoteEngine) -> str:
    """Transcribes a part; returns empty if it went well or the error (already reported as its step's fail)."""
    try:
        transcribe_job(work_root, job, reporter, note_engine)
    except CodedError as error:
        return str(error)
    except Exception as error:
        logger.exception("The transcription of the part %s failed", job.key)
        reporter.fail(part_step(job.key, job_steps(job)[0][0]), ErrorInfo.from_process_exception(error))
        return str(error)
    return ""


def report_part_up_to_date(paths: WorkPaths, job: TrackJob, reporter: ProgressReporter) -> None:
    """A part whose notes are current is not transcribed again: its steps end as up to date, the first one with the
    seconds its earlier run took (`seconds` of its entry in tracks.json) so that the row can still show them."""
    seconds = read_tracks_manifest(paths)["tracks"].get(job.key, {}).get("seconds")
    for index, (step, _) in enumerate(job_steps(job)):
        reporter.up_to_date(part_step(job.key, step), seconds if index == 0 else None)


def transcribe_tracks(work_root: Path, reporter: ProgressReporter, is_redo: bool = False,
                      cpu_parallel_parts: int = CPU_PARALLEL_PARTS) -> dict[str, str]:
    """Transcribes the parts whose track is final (`select_ready_jobs`) and returns the errors per part (empty if all
    went well). Without `is_redo`, a part whose notes are newer than its audio and made for its current engine is
    skipped. The note engines run as
    workers that live for the whole run (`EngineWorkers`): each model loads once, not once per part."""
    paths = WorkPaths(Path(work_root))
    jobs = select_ready_jobs(paths)
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    transcribed = transcribed_entries(paths)
    reporter.plan(build_combined_plan(jobs))
    pending = []
    for job in jobs:
        unit = job.part.unit
        reporter.subject(part_step(job.key, job_steps(job)[0][0]), "instrument", [job.part.instrument or ""],
                         engine=job.engine, unit={"head": unit.head, "name": unit.name} if unit is not None else None)
        if (not is_redo and job_notes_file(paths, job).is_file()
                and not is_part_outdated(paths, manifest, transcribed, job)):
            report_part_up_to_date(paths, job, reporter)
            continue
        pending.append(job)
    errors: dict[str, str] = {}
    with EngineWorkers() as workers, ThreadPoolExecutor(max_workers=max(1, cpu_parallel_parts)) as pool:
        futures = {job.key: pool.submit(run_job, paths.root, job, reporter, workers.run)
                   for job in pending if not job.is_gpu}
        for job in pending:
            if job.is_gpu:
                errors[job.key] = run_job(paths.root, job, reporter, workers.run)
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
