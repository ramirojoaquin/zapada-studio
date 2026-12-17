"""Versions of the steps of the pipeline: what a step's processing is called today, what a work's outputs were made
with, and from both whether a step is up to date (docs/formats.md, "Transcription/steps/").

Each step has a version in `STEP_VERSIONS`, raised when its processing changes (a new model, a new algorithm, a fix
that changes the result), together with a short line that says what improved. When a step finishes, the command line
writes `steps/<step>.json` with the version it ran (`record_step_run`). An output without a record, or with the record
of an older version, is outdated: there is no migration for works made before the records existed.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from zapada.files import write_json_atomically
from zapada.progress import DEVICES
from zapada.separation.stem_curation import read_confirmed_drums_kind
from zapada.works import input_fingerprints, pipeline
from zapada.works.media import MediaKind
from zapada.works.pipeline import OUTDATED_STEP_VERSION, StageState, StageStatus
from zapada.works.stages import (
    ANALYZE_STAGE,
    BEATS_STAGE,
    CHORDS_STAGE,
    CURATE_STEMS_STAGE,
    LYRICS_STAGE,
    SCORE_STAGE,
    SEPARATE_DRUMS_STAGE,
    SEPARATE_OTHERS_STAGE,
    SEPARATE_STEMS_STAGE,
    SEPARATE_VOCALS_STAGE,
    SING_LYRICS_STAGE,
    STRUCTURE_STAGE,
    TRACKS_ANALYSIS_STAGE,
    TRACKS_TRANSCRIPTION_STAGE,
)
from zapada.works.work import WorkPaths

LOGGER = logging.getLogger(__name__)

RECORD_VERSION_KEY = "version"
RECORD_ENGINE_KEY = "engine"
RECORD_FINISHED_KEY = "finished_at"
RECORD_DEVICES_KEY = "devices"
# Tolerance when comparing the date of an output with the start of the step: file systems round the dates.
FILE_DATE_TOLERANCE_SECONDS = 2.0


@dataclass(frozen=True)
class StepVersion:
    """`version` is raised when the processing of the step changes; `engine` is the name of the model or software
    that does the work (shown as it is, a proper name; empty when the step is the app's own processing, which the
    Work panel does not credit); `improvement` is one short line, in English, with what the
    current version does better than the previous one (the app translates it, see app/tasks/step_labels.py)."""

    version: int
    engine: str
    improvement: str


# In the order of the pipeline. Fetch and the score import are not here: they bring the work in, they are not redone
# to improve them.
STEP_VERSIONS: dict[str, StepVersion] = {
    SEPARATE_STEMS_STAGE: StepVersion(1, "BS-Roformer-SW", "Separates the 6 instruments with the current model."),
    CURATE_STEMS_STAGE: StepVersion(4, "",
                                    "Names each of the 6 tracks by the instrument it hears and asks when its name is "
                                    "wrong."),
    SEPARATE_VOCALS_STAGE: StepVersion(1, "BS-RoFormer Karaoke", "Splits the lead and backing vocals."),
    # Still 1: a drum kit is split as before. The percussion 0.3.6 left whole is outdated by its skip reason
    # (`pipeline.is_split_from_older_version`), so raising the version would redo the split of every drum kit.
    SEPARATE_DRUMS_STAGE: StepVersion(1, "MDX23C DrumSep",
                                      "Splits percussion into its instruments too, each named by its sound."),
    # Version 3 changed only the curation (the classifier's evidence among overlapping heads): a work with current
    # heads curates again in seconds instead of separating again (`runtime.engines.recurates_instead`).
    SEPARATE_OTHERS_STAGE: StepVersion(3, "MVSep Mega 53",
                                       "Our own classifier decides the instrument when several separated tracks "
                                       "hold the same sound, and asks by family when it is not sure."),
    TRACKS_ANALYSIS_STAGE: StepVersion(1, "", "Draws the spectrogram of each separated track."),
    ANALYZE_STAGE: StepVersion(1, "", "Draws the spectrogram with the current resolution."),
    BEATS_STAGE: StepVersion(2, "Beat This!",
                             "Steadier bars: syncopated accents and off-beats no longer count as beats."),
    LYRICS_STAGE: StepVersion(1, "WhisperX", "Transcribes the lyrics with their words and syllables."),
    TRACKS_TRANSCRIPTION_STAGE: StepVersion(2, "", "Tries several engines on each track and keeps the one whose notes "
                                                   "best match its audio; a higher sensitivity finds more notes."),
    SCORE_STAGE: StepVersion(2, "", "Keeps one meter for the whole song and names each percussion staff."),
    CHORDS_STAGE: StepVersion(2, "NNLS Chroma", "Reads the general chords and their expanded colors from the audio "
                                                "and the notes of the accompaniment and the bass."),
    STRUCTURE_STAGE: StepVersion(1, "", "Finds the sections of the song."),
    SING_LYRICS_STAGE: StepVersion(1, "OpenUtau + CHiAKi",
                                   "Sings the lyrics over the lead vocals notes with the CHiAKi voice."),
}


@dataclass(frozen=True)
class StepRecord:
    version: int
    engine: str
    finished_at: datetime | None = None
    # The processors the run used (values of zapada.progress.DEVICES), as its engines reported them; empty when the
    # record is older than the field or no engine reported one.
    devices: tuple[str, ...] = ()


@dataclass(frozen=True)
class StepReport:
    """What the Work panel shows of a step: its state (done, missing, outdated; never "not applicable", the steps that
    do not apply are not listed), when it was made and with which engine, and why it is outdated."""

    stage: str
    status: StageStatus
    produced_at: datetime | None
    engine: str
    outdated_reason: str
    improvement: str
    is_on_demand: bool = False
    devices: tuple[str, ...] = ()
    # What the drums step splits (DRUM_KIT or PERCUSSION) according to the curation; empty for any other step or while
    # the drums are not settled.
    drums_kind: str = ""

    @property
    def is_outdated_by_version(self) -> bool:
        """Made by an older version of the app: an older version of the step, or an output in a format no longer
        read."""
        return (self.status == StageStatus.OUTDATED
                and self.outdated_reason in (OUTDATED_STEP_VERSION, pipeline.OUTDATED_FORMAT))


def read_step_record(paths: WorkPaths, stage: str) -> StepRecord | None:
    """The record of the version a step ran, or None if there is none or it is unreadable (an unreadable record
    counts as no record: the step shows as outdated and redoing it writes a new one)."""
    path = paths.step_record_file(stage)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        finished = document.get(RECORD_FINISHED_KEY)
        devices = tuple(str(device) for device in document.get(RECORD_DEVICES_KEY, ()) if device in DEVICES)
        return StepRecord(int(document[RECORD_VERSION_KEY]), str(document.get(RECORD_ENGINE_KEY, "")),
                          datetime.fromisoformat(finished) if isinstance(finished, str) else None, devices)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as error:
        LOGGER.warning("Cannot read the record of the step %s in %s: %s", stage, paths.root, error)
        return None


def is_recorded_current(paths: WorkPaths, stage: str) -> bool:
    record = read_step_record(paths, stage)
    return record is not None and record.version >= STEP_VERSIONS[stage].version


def was_written_since(paths: WorkPaths, stage: str, started_at: float) -> bool:
    """Whether the step wrote any of its outputs after `started_at` (seconds since the epoch): a run that found its
    work already done and wrote nothing did not make the outputs it leaves."""
    outputs, _ = pipeline.stage_files(paths, stage)
    return any(path.is_file() and path.stat().st_mtime >= started_at - FILE_DATE_TOLERANCE_SECONDS
               for path in outputs)


def record_step_run(root: Path, stage: str, started_at: float) -> bool:
    """Writes the record of `stage` with its current version once it finished well; returns whether it did. A step that
    is not versioned, or that wrote nothing since `started_at`, leaves no record. A write error is logged and does not
    fail the step: its outputs are good and it only shows as outdated."""
    if stage not in STEP_VERSIONS:
        return False
    paths = WorkPaths(root)
    if not was_written_since(paths, stage, started_at):
        return False
    current = STEP_VERSIONS[stage]
    try:
        document = {RECORD_VERSION_KEY: current.version, RECORD_ENGINE_KEY: current.engine,
                    RECORD_FINISHED_KEY: datetime.fromtimestamp(time.time()).isoformat(timespec="seconds")}
        fingerprint = input_fingerprints.input_fingerprint(paths, stage)
        if fingerprint is not None:
            document[input_fingerprints.RECORD_INPUTS_KEY] = fingerprint
        write_json_atomically(paths.step_record_file(stage), document)
    except OSError as error:
        LOGGER.warning("Cannot write the record of the step %s in %s: %s", stage, root, error)
        return False
    return True


def record_step_devices(root: Path, stage: str, devices: set[str], started_at: datetime) -> bool:
    """Adds to the record of `stage` the processors its run used (`devices`, values of zapada.progress.DEVICES), as
    the app heard them from the run's progress; returns whether it did. Only a record written by that run (finished
    since `started_at`) takes them: a run that skipped left the record of an earlier one, whose devices are not these.
    A write error is logged: the step is done all the same, the Work panel just does not say where it ran."""
    known = sorted(device for device in devices if device in DEVICES)
    if stage not in STEP_VERSIONS or not known:
        return False
    paths = WorkPaths(root)
    record = read_step_record(paths, stage)
    if (record is None or record.finished_at is None
            or record.finished_at < started_at - timedelta(seconds=FILE_DATE_TOLERANCE_SECONDS)):
        return False
    document = {RECORD_VERSION_KEY: record.version, RECORD_ENGINE_KEY: record.engine,
                RECORD_FINISHED_KEY: record.finished_at.isoformat(timespec="seconds"), RECORD_DEVICES_KEY: known}
    recorded_inputs = input_fingerprints.read_recorded_inputs(paths, stage)
    if recorded_inputs:
        document[input_fingerprints.RECORD_INPUTS_KEY] = recorded_inputs
    try:
        write_json_atomically(paths.step_record_file(stage), document)
    except OSError as error:
        LOGGER.warning("Cannot add the devices to the record of the step %s in %s: %s", stage, root, error)
        return False
    return True


def last_run_at(state: StageState, record: StepRecord | None) -> datetime | None:
    """When the step last wrote its result: the later of its oldest output and the end of its last run that wrote
    something (the record). A step that works part by part (transcribe-tracks, analyze-tracks) rewrites only the parts
    whose input changed, so its oldest output keeps the date of an earlier run."""
    if record is None or record.finished_at is None or state.produced_at is None:
        return state.produced_at
    return max(state.produced_at, record.finished_at)


def report_step(paths: WorkPaths, state: StageState) -> StepReport:
    current = STEP_VERSIONS[state.stage]
    status, reason = state.status, state.outdated_reason or ("input-changed" if state.newer_input else "")
    record = read_step_record(paths, state.stage) if state.status in (StageStatus.DONE, StageStatus.OUTDATED) else None
    if status == StageStatus.DONE and (record is None or record.version < current.version):
        status, reason = StageStatus.OUTDATED, OUTDATED_STEP_VERSION
    engine = record.engine if record and record.engine else ""
    return StepReport(state.stage, status, last_run_at(state, record), engine,
                      reason, current.improvement,
                      pipeline.STAGES_BY_ID[state.stage].is_on_demand or state.is_declined,
                      record.devices if record else (),
                      read_confirmed_drums_kind(paths.curation_file) if state.stage == SEPARATE_DRUMS_STAGE else "")


def report_steps(paths: WorkPaths, kind: MediaKind = MediaKind.VIDEO) -> list[StepReport]:
    """The steps the Work panel lists, in pipeline order: the versioned ones that apply to this work. A step the work
    cannot run (a MIDI has nothing to separate, a discarded track nothing to split) is not listed."""
    states = pipeline.derive_stage_states(paths, kind)
    return [report_step(paths, states[stage.id]) for stage in pipeline.STAGES
            if stage.id in STEP_VERSIONS and states[stage.id].status != StageStatus.NOT_APPLICABLE]


def outdated_by_version(reports: list[StepReport], active_stages: set[str]) -> list[StepReport]:
    """The steps a work was made with an older version of, except those the queue is already running for it and those
    made on demand (the score: it is redone where it is used, not offered by the Reprocess notice)."""
    return [report for report in reports if report.is_outdated_by_version and not report.is_on_demand
            and report.stage not in active_stages]


@dataclass(frozen=True)
class ReprocessPlan:
    """What the Reprocess dialog offers: `required` are the steps that are outdated or missing (checked by default);
    `conditional` are the done steps downstream of them, which are redone only if what they read changed once the
    steps before them are redone (unchecked by default, the person can force them)."""

    required: list[str]
    conditional: list[str]


def _reprocess_candidates(paths: WorkPaths, kind: MediaKind, active_stages: set[str],
                          redone: set[str] | frozenset[str]) -> dict[str, StepReport]:
    """The steps Reprocess may plan, by id: not made on demand or left out at import, not inapplicable, not already in
    the queue and not redone in this same Reprocess."""
    return {report.stage: report for report in report_steps(paths, kind)
            if not report.is_on_demand and report.status != StageStatus.NOT_APPLICABLE
            and pipeline.STAGES_BY_ID[report.stage].is_in_remaining
            and report.stage not in active_stages and report.stage not in redone}


def plan_reprocess(paths: WorkPaths, kind: MediaKind, active_stages: set[str], chosen: set[str] | None = None,
                   redone: set[str] | frozenset[str] = frozenset(),
                   forced: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """What Reprocess runs next, in pipeline order: the outdated steps (made by an older version, in a format no longer
    read or older than their inputs; only those in `chosen` when the person picked some), the missing ones, those in
    `forced` (a done step the person asked to redo), and each step that reads the output of one already `redone` in
    this same Reprocess whose inputs changed (`input_fingerprints.has_changed_inputs`: redoing a step that gives the
    same result leaves what follows it as it is). The steps already redone are left out of the result, and so are
    those made on demand or left out at import, those that do not apply and those already in the queue."""
    candidates = _reprocess_candidates(paths, kind, active_stages, redone)
    included = {stage for stage, report in candidates.items()
                if report.status == StageStatus.MISSING
                or (report.status == StageStatus.OUTDATED and (chosen is None or stage in chosen))
                or stage in forced}
    for stage in candidates:
        if (stage not in included and pipeline.direct_upstream_stages(stage) & redone
                and input_fingerprints.has_changed_inputs(paths, stage)):
            included.add(stage)
    return [stage.id for stage in pipeline.STAGES if stage.id in included]


def plan_reprocess_sections(paths: WorkPaths, kind: MediaKind, active_stages: set[str]) -> ReprocessPlan:
    """The steps the Reprocess dialog lists: those that are outdated or missing, and apart those done steps that read
    what the first ones give and are redone only if it changes."""
    required = plan_reprocess(paths, kind, active_stages)
    candidates = _reprocess_candidates(paths, kind, active_stages, frozenset())
    downstream = set().union(*(pipeline.downstream_stages(stage) for stage in required)) if required else set()
    return ReprocessPlan(required, [stage.id for stage in pipeline.STAGES
                                    if stage.id in candidates and stage.id in downstream
                                    and stage.id not in required])


def record_input_baselines(paths: WorkPaths, stages: list[str]) -> None:
    """Stores in the record of each done step of `stages` the fingerprint of the inputs it was made from, when the
    record has none (a work made before the fingerprints): the step is not outdated, so today's inputs are the ones it
    read. It must be called before the steps it reads are redone. A write error is logged and leaves the step to be
    redone with them."""
    for stage in stages:
        if stage not in STEP_VERSIONS or input_fingerprints.read_recorded_inputs(paths, stage):
            continue
        fingerprint = input_fingerprints.input_fingerprint(paths, stage)
        record_path = paths.step_record_file(stage)
        if fingerprint is None or not record_path.is_file():
            continue
        try:
            document = json.loads(record_path.read_text(encoding="utf-8"))
            document[input_fingerprints.RECORD_INPUTS_KEY] = fingerprint
            write_json_atomically(record_path, document)
        except (OSError, ValueError) as error:
            LOGGER.warning("Cannot store the inputs in the record of the step %s in %s: %s", stage, paths.root, error)


def prepare_reprocess_inputs(paths: WorkPaths, plan: ReprocessPlan) -> None:
    """Reads, before the first step of a Reprocess runs, what the fingerprints need: stores the baselines of the done
    steps (`record_input_baselines`) and hashes the inputs of the steps to redo, so that the comparisons made while the
    Reprocess runs find every unchanged file already hashed (`input_fingerprints.hash_file_content` remembers them by
    path, date and size). It reads whole audio files: run it outside the interface thread."""
    record_input_baselines(paths, plan.conditional)
    for stage in plan.required:
        input_fingerprints.input_fingerprint(paths, stage)


def reprocess_first_steps(stages: list[str]) -> list[str]:
    """The steps of a Reprocess plan that are queued at once: with the curation of the separation in the plan, only
    those that do not depend on it, because what follows it (which separations apply, which parts exist) is known
    once it ends (the same order an import follows, pipeline.steps_after_separation)."""
    if CURATE_STEMS_STAGE not in stages:
        return list(stages)
    after_curation = pipeline.downstream_stages(CURATE_STEMS_STAGE)
    return [stage for stage in stages if stage not in after_curation]
