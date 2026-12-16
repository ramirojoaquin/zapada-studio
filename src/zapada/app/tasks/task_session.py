"""A user action followed from start to end: the queue jobs that make it and the rows the progress dialog shows
(task_progress.py).

It serves any action that queues jobs: generating the score, redoing a step, completing what is missing, importing
the PDF of a score. The rows come from the plan events each job sends (there is no fixed list). The import of a work
(import_session.py) extends it with the fetch and the pipeline that runs right after.
"""
from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

from zapada.app.tasks.jobs import (
    FINISHED_STEP_STATUSES,
    Job,
    JobQueue,
    JobStatus,
    StepStatus,
    ThroughputWindow,
    dependent_stages,
    elapsed_of,
)
from zapada.app.tasks.step_groups import StepGroup, job_drums_kind, job_groups
from zapada.app.tasks.step_labels import (
    DRUMS_STAGE,
    REMAINING_STEPS_LABEL,
    group_label,
    held_answers,
    held_note,
    stage_label,
    stage_row_label,
)
from zapada.app.ui.live_text import Text, resolve_text, translate
from zapada.app.ui.workers import LatestTask
from zapada.audio.analyze_tracks import pending_tracks
from zapada.audio.track_spectrogram import track_audio_files
from zapada.errors import NO_ERROR, CodedError, ErrorInfo
from zapada.separation.stem_curation import read_confirmed_drums_kind
from zapada.transcription.tracks_transcription import (
    TrackJob,
    part_group,
    part_separation_stage,
    pending_separation_stages,
    select_jobs_or_none,
)
from zapada.works import pipeline
from zapada.works.work import WorkPaths

if TYPE_CHECKING:
    from zapada.app.tasks.pipeline_runner import PipelineRunner

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PlannedContinuation:
    """What a continuation returns when deciding what follows needs to read files (hashing audio): `read` runs in a
    background thread and only reads; `enqueue` then runs on the interface thread with its result and gives the jobs
    to queue (or None, as a continuation does)."""

    read: Callable[[], object]
    enqueue: Callable[[object], list[Job] | None]


@dataclass
class TaskRequest:
    """What is needed to open the dialog of an action: what to queue and what to offer at the end.

    `enqueue` queues and returns the jobs (empty if there was nothing to do). `final_label` is the text of the
    dialog's final button and `on_finish` what it does; with `finishes_itself` it runs by itself when everything
    ended well. `stages` are the steps the action is going to redo from scratch: the main window looks at them before
    queuing so it does not overwrite corrected lyrics without asking.
    """

    root: Path
    title: str
    heading: Text
    enqueue: Callable[[], list[Job]]
    final_label: Text | None = None
    on_finish: Callable[[], None] | None = None
    finishes_itself: bool = False
    stages: tuple[str, ...] = ()
    # Steps that are not queued now but run once a step of the action brings them something to do
    # (pipeline.FOLLOW_UP_TRIGGERS): a separation run by hand is followed by the notes of its tracks.
    follow_up_stages: tuple[str, ...] = ()
    # Steps of the action that are queued later, when a step of it ends (`continuation`): the dialog shows them as
    # pending until then.
    expected_stages: tuple[str, ...] = ()
    # Called when a job of the action ends: the jobs it queued for what that result allows (Reprocess queues what
    # follows the curation once it ends), or None if that job was not the one awaited.
    continuation: Callable[[Job], list[Job] | PlannedContinuation | None] | None = None


@dataclass
class TaskRow:
    """A row of the dialog: a group of steps of a job (docs/app.md), or a job without a plan yet."""

    key: str
    label: str
    status: StepStatus = StepStatus.PENDING
    job: Job | None = None
    group: StepGroup | None = None
    error: ErrorInfo = NO_ERROR
    # A held step (`TaskSession.held_stages`): what it says under its name and the (choice, button text) it offers.
    note: str = ""
    answers: tuple[tuple[str, str], ...] = ()
    # What the drums step of this row splits (DRUM_KIT or PERCUSSION), empty for any other row or while unknown.
    drums_kind: str = ""
    # A track of a step that works track by track which has no plan yet: its group id (the track waits for the
    # separation that gives it) and the rows of the tracks a step row stands for, to add up their times.
    track_group: str = ""
    tracks: tuple[TaskRow, ...] = ()

    @property
    def group_id(self) -> str:
        return self.group.id if self.group is not None else self.track_group


JOB_STATUS_TO_STEP = {
    JobStatus.QUEUED: StepStatus.PENDING,
    JobStatus.RUNNING: StepStatus.RUNNING,
    JobStatus.DONE: StepStatus.DONE,
    JobStatus.FAILED: StepStatus.FAILED,
    JobStatus.CANCELLED: StepStatus.CANCELLED,
}


def has_failed_row(rows: list[TaskRow]) -> bool:
    return any(row.status == StepStatus.FAILED for row in rows)


class TaskSession(QObject):
    """`changed` is emitted when something the dialog shows changes (an event of a job, an error when queuing)."""

    changed = Signal()

    def __init__(self, queue: JobQueue, runner: PipelineRunner, heading: Text, title: str, root: Path,
                 jobs: list[Job], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.runner = runner
        self.heading = heading
        self.title = title
        self.root = root
        self.jobs: list[Job] = list(jobs)
        self.pending_stages: list[str] = []
        # Announced steps that cannot be queued yet (they depend on a decision or a result): they show as pending at the
        # end of the list and the count adjusts when they are replaced by the real ones.
        self.expected_stages: list[str] = []
        # Steps that will not be queued, with why (pipeline.held_after_separation): they stay in the list as skipped,
        # or waiting for an answer, so a step the import announced never vanishes.
        self.held_stages: dict[str, str] = {}
        self.error = NO_ERROR
        self.final_label: Text | None = None
        self.on_finish: Callable[[], None] | None = None
        self.finishes_itself = False
        self.has_finished = False
        # Steps of this action whose inputs arrived in pieces (pipeline.FOLLOW_UP_TRIGGERS) and got a new piece since
        # they last ran.
        self.due_follow_ups: set[str] = set()
        # Follow-ups that may join the action without a previous run in it (TaskRequest.follow_up_stages).
        self.joining_follow_ups: set[str] = set()
        self.continuation: Callable[[Job], list[Job] | PlannedContinuation | None] | None = None
        # Jobs that ended and whose continuation has not been asked yet, one at a time: the answer of one (what is
        # already queued) is what the next one plans from.
        self._ended_jobs: deque[Job] = deque()
        self._continuation_task = LatestTask("read what follows a step", self)
        self._continuation_task.finished.connect(self._apply_continuation)
        self._continuation_task.failed.connect(self._fail_continuation)
        self._planned: PlannedContinuation | None = None
        self.throughput = ThroughputWindow()
        self._expected: list[TrackJob] = []
        self._expected_signature: tuple | None = None
        self._spectrogram: tuple[int, int, list[str]] | None = None
        self._spectrogram_signature: tuple | None = None
        queue.job_changed.connect(self._on_job_event)
        queue.job_finished.connect(self._on_job_event)

    @classmethod
    def from_request(cls, queue: JobQueue, runner: PipelineRunner, request: TaskRequest, jobs: list[Job],
                     parent: QObject | None = None) -> TaskSession:
        session = cls(queue, runner, request.heading, request.title, request.root, jobs, parent)
        session.final_label = request.final_label
        session.on_finish = request.on_finish
        session.finishes_itself = request.finishes_itself
        session.joining_follow_ups = set(request.follow_up_stages)
        session.expected_stages = list(request.expected_stages)
        session.continuation = request.continuation
        return session

    def continue_after(self, job: Job) -> None:
        """A job of this action ended: queues what the action's continuation asks for after it, which replaces the
        announced steps."""
        if self.continuation is None or not self.owns(job) or job.is_active:
            return
        self._ended_jobs.append(job)
        self._continue_with_next()

    def _continue_with_next(self) -> None:
        while self._planned is None and self._ended_jobs:
            job = self._ended_jobs.popleft()
            try:
                result = self.continuation(job)
            except (OSError, ValueError, CodedError) as error:
                self._fail_with(job.stage, error)
                continue
            if isinstance(result, PlannedContinuation):
                self._planned = result
                self._continuation_task.start(result.read)
                self.changed.emit()
            else:
                self._add_continuation_jobs(result)

    def _apply_continuation(self, read_result: object) -> None:
        planned, self._planned = self._planned, None
        try:
            jobs = planned.enqueue(read_result)
        except (OSError, ValueError, CodedError) as error:
            self._fail_with("", error)
        else:
            self._add_continuation_jobs(jobs)
        self._continue_with_next()

    def _fail_continuation(self, message: str) -> None:
        self._planned = None
        logger.error("Could not read what follows a step in %s: %s", self.root, message)
        self.error = ErrorInfo.from_exception(RuntimeError(message))
        self.changed.emit()
        self._continue_with_next()

    def _fail_with(self, stage: str, error: Exception) -> None:
        logger.error("Could not queue what follows %s in %s: %s", stage, self.root, error)
        self.error = ErrorInfo.from_exception(error)
        self.changed.emit()

    def _add_continuation_jobs(self, jobs: list[Job] | None) -> None:
        if jobs is None:
            return
        self.expected_stages = []
        self.jobs.extend(jobs)
        self.error = NO_ERROR
        self.changed.emit()

    def owns(self, job: Job) -> bool:
        return job in self.jobs

    def _on_job_event(self, job: Job) -> None:
        if not self.owns(job):
            return
        self.throughput.add(self.queue.clock(), self.overall_fraction())
        self.changed.emit()

    @property
    def heading_text(self) -> str:
        return resolve_text(self.heading)

    @property
    def final_text(self) -> str:
        return resolve_text(self.final_label) if self.final_label is not None else ""

    @property
    def has_final_action(self) -> bool:
        return self.final_label is not None

    @property
    def can_finish(self) -> bool:
        """Whether the final button can be used now (the import waits for the work to change folder)."""
        return True

    @property
    def is_succeeded(self) -> bool:
        return bool(self.jobs) and not self.is_active and all(job.status == JobStatus.DONE for job in self.jobs)

    def finish(self) -> None:
        """Does what the final button offers (open the work, see the score, save the export)."""
        self.has_finished = True
        if self.on_finish is not None:
            self.on_finish()

    def retry(self, job: Job | None) -> None:
        """Retries the failed step together with what depended on it and did not run."""
        if job is None:
            return
        dependents = dependent_stages(job.stage)
        stale = [job] + [other for other in self.jobs
                         if other.status == JobStatus.CANCELLED and other.stage in dependents]
        try:
            requests = [self.runner.request(self.root, other.stage) for other in stale]
        except (OSError, ValueError, CodedError) as error:
            logger.error("Could not retry %s: %s", job.stage, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()
            return
        group = self.queue.enqueue_group(REMAINING_STEPS_LABEL, self.root, requests)
        self._replace(stale, group.jobs)

    def refresh_follow_ups(self, job: Job) -> None:
        """Keeps the steps whose inputs arrive in pieces following them (pipeline.FOLLOW_UP_TRIGGERS): when a step of
        this action that brings a new piece ends well (a separation gives tracks and parts, separate-others the heads
        the chords take out, the lyrics the words of the sections), the step that reads it runs again once it is not
        active, if it has something to do (pipeline.needs_follow_up: the spectrograms and the notes compute only what
        is missing or outdated). A queued run sees the new piece when it starts, so it is not run twice; the new run
        takes the place of the old one in the list, which keeps a single row."""
        if not self.owns(job) or job.is_active:
            return
        if job.status == JobStatus.DONE:
            self.due_follow_ups.update(stage for stage, triggers in pipeline.FOLLOW_UP_TRIGGERS.items()
                                       if job.stage in triggers)
        for stage in [stage for stage in pipeline.FOLLOW_UP_TRIGGERS if stage in self.due_follow_ups]:
            self._run_follow_up(stage)

    def _run_follow_up(self, stage: str) -> None:
        previous = next((other for other in reversed(self.jobs) if other.stage == stage), None)
        if previous is None and stage not in self.joining_follow_ups:
            return
        if previous is not None and previous.is_active:
            return
        self.due_follow_ups.discard(stage)
        # A failed run is tried again with the new piece: the error of one part must not leave the parts of a later
        # separation without notes. A cancelled one stays as the person left it.
        if previous is not None and previous.status not in (JobStatus.DONE, JobStatus.FAILED):
            return
        try:
            if not pipeline.needs_follow_up(WorkPaths(self.root), stage):
                return
            request = self.runner.request(self.root, stage)
        except (OSError, ValueError, CodedError) as error:
            logger.error("Could not queue %s again for the new results of %s: %s", stage, self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()
            return
        old_group = self.queue.group_of(previous) if previous is not None else None
        group = self.queue.enqueue_group(old_group.label if old_group else REMAINING_STEPS_LABEL, self.root, [request])
        if previous is None:
            self.jobs.extend(group.jobs)
            self.error = NO_ERROR
            self.changed.emit()
            return
        self._replace([previous], group.jobs)

    def _replace(self, stale: list[Job], fresh: list[Job]) -> None:
        first = min(self.jobs.index(job) for job in stale)
        self.jobs = [job for job in self.jobs if job not in stale]
        self.jobs[first:first] = fresh
        self.error = NO_ERROR
        self.changed.emit()

    @property
    def is_blocked(self) -> bool:
        """Something earlier failed or was cancelled and what follows will not be queued."""
        return False

    @property
    def is_active(self) -> bool:
        if any(job.is_active for job in self.jobs) or self._planned is not None or self._ended_jobs:
            return True
        return bool(self.pending_stages) and not self.is_blocked and not self.error

    @property
    def has_unfinished_jobs(self) -> bool:
        return any(job.is_active for job in self.jobs)

    def rows(self) -> list[TaskRow]:
        rows: list[TaskRow] = []
        for position, job in enumerate(self.jobs):
            rows.extend(self._job_rows(position, job))
        rows.extend(self._pending_row(stage) for stage in self.pending_stages)
        rows.extend(self._expected_row(stage) for stage in self.expected_stages)
        rows.extend(self._held_row(stage, reason) for stage, reason in self.held_stages.items())
        return rows

    def _held_row(self, stage: str, reason: str) -> TaskRow:
        answers = held_answers(reason)
        kind = self._drums_kind(stage)
        return TaskRow(f"held:{stage}", stage_row_label(stage, kind),
                       StepStatus.WAITING if answers else StepStatus.SKIPPED, note=held_note(reason), answers=answers,
                       drums_kind=kind)

    def _drums_kind(self, stage: str) -> str:
        """What the drums step splits according to the work's curation, for a row that has no plan yet."""
        if stage != DRUMS_STAGE:
            return ""
        return read_confirmed_drums_kind(WorkPaths(self.root).curation_file)

    def answer_held(self, stage: str, choice: str) -> None:
        """The person answered the question a held step waits on; only an import holds steps."""
        raise NotImplementedError(f"{type(self).__name__} holds no step to answer")

    def _expected_row(self, stage: str) -> TaskRow:
        """An announced step that will no longer run (the task ended or was stopped without queuing it) shows as not
        run."""
        row = self._pending_row(stage)
        row.key = f"expected:{stage}"
        if not self.is_active and row.status == StepStatus.PENDING:
            row.status = StepStatus.CANCELLED
        return row

    def _pending_row(self, stage: str) -> TaskRow:
        kind = self._drums_kind(stage)
        row = TaskRow(f"pending:{stage}", stage_row_label(stage, kind), drums_kind=kind)
        if self.is_blocked:
            row.status = StepStatus.CANCELLED
        elif self.error:
            row.status, row.error = StepStatus.FAILED, self.error
        return row

    def _job_rows(self, position: int, job: Job) -> list[TaskRow]:
        key = f"{position}:{job.stage}"
        kind = job_drums_kind(job)
        if not job.steps:
            return [TaskRow(key, stage_row_label(job.stage, kind), JOB_STATUS_TO_STEP[job.status], job=job,
                            error=job.error if job.status in (JobStatus.FAILED, JobStatus.CANCELLED) else NO_ERROR,
                            drums_kind=kind)]
        groups = [group for group in job_groups(job) if group.visible_steps]
        rows = [TaskRow(f"{key}:{group.id}", group.label, group.status, job=job, group=group, error=group.error,
                        drums_kind=kind) for group in groups]
        self._mark_waiting_spectrograms(job, rows)
        return rows + self._waiting_track_rows(key, job, {group.id for group in groups})

    def _mark_waiting_spectrograms(self, job: Job, rows: list[TaskRow]) -> None:
        """The spectrograms of the separated tracks are not finished while a separation will still add tracks: the one
        row of the step keeps running, says how many tracks have theirs and which separation it waits for."""
        if job.stage != pipeline.TRACKS_ANALYSIS_STAGE or job.status not in (JobStatus.RUNNING, JobStatus.DONE):
            return
        if not self.is_active or not rows:
            return
        progress = self._spectrogram_progress(job)
        if progress is None:
            return
        done, total, waiting = progress
        for row in rows:
            if row.status in (StepStatus.DONE, StepStatus.SKIPPED):
                row.status = StepStatus.RUNNING
            names = ", ".join(stage_label(stage) for stage in waiting)
            row.note = (translate("TaskProgress", "{done} of %n tracks", None, total).format(done=done)
                        + "  ·  " + translate("TaskProgress", "Waiting for {separation}").format(separation=names))

    def _spectrogram_progress(self, job: Job) -> tuple[int, int, list[str]] | None:
        """(tracks with their spectrogram, tracks the work will have, separations still to run), or None when no
        separation is pending; read from the disk once per state of the jobs and of the batch."""
        signature = (id(job), tuple((other.id, other.status) for other in self.jobs),
                     sum(step.done or 0 for step in job.steps), tuple(self.pending_stages))
        if self._spectrogram_signature != signature:
            paths = WorkPaths(self.root)
            pending = pending_separation_stages(paths)
            if not pending:
                self._spectrogram = None
            else:
                files = track_audio_files(paths)
                ready = len(files) - len(pending_tracks(paths))
                expected = [track_job for track_job in select_jobs_or_none(paths)
                            if part_separation_stage(track_job.part) in pending]
                self._spectrogram = (max(ready, 0), len(files) + len(expected),
                                     [stage for stage in pipeline.PART_SEPARATION_STAGES if stage in pending])
            self._spectrogram_signature = signature
        return self._spectrogram

    def _waiting_track_rows(self, key: str, job: Job, planned: set[str]) -> list[TaskRow]:
        """The tracks the notes of this action will still bring, which wait for their separation: listed from the
        start under the one step, so the step reads as a single run that fills in track by track."""
        if job.stage != pipeline.TRACKS_TRANSCRIPTION_STAGE or job.status not in (JobStatus.RUNNING, JobStatus.DONE):
            return []
        if not self.is_active:
            return []
        waiting = []
        for track_job in self._expected_tracks(job):
            separation = part_separation_stage(track_job.part)
            group_id = part_group(track_job.key)
            if group_id in planned or not separation:
                continue
            note = translate("TaskProgress", "Waiting for {separation}").format(
                separation=stage_label(separation))
            waiting.append(TaskRow(f"{key}:{group_id}", group_label(group_id), StepStatus.PENDING, job=job,
                                   note=note, track_group=group_id))
        return waiting

    def _expected_tracks(self, job: Job) -> list[TrackJob]:
        """The parts of the work that still lack their notes because their separation has not ended; read from the
        disk once per state of the jobs (the separations end through job events)."""
        signature = (id(job), tuple((other.id, other.status) for other in self.jobs))
        if self._expected_signature != signature:
            paths = WorkPaths(self.root)
            pending = pending_separation_stages(paths)
            self._expected = [track_job for track_job in select_jobs_or_none(paths)
                              if part_separation_stage(track_job.part) in pending]
            self._expected_signature = signature
        return self._expected

    def counts(self, rows: list[TaskRow] | None = None) -> tuple[int, int]:
        """(finished steps, steps of the plan): what has not sent its plan yet counts as one step. `rows` are the
        ones already built for this refresh, if any."""
        rows = self.rows() if rows is None else rows
        return sum(row.status in FINISHED_STEP_STATUSES for row in rows), len(rows)

    @property
    def has_failure(self) -> bool:
        return has_failed_row(self.rows())

    def failed_row(self) -> TaskRow | None:
        return next((row for row in self.rows() if row.status == StepStatus.FAILED), None)

    def overall_fraction(self) -> float:
        """Average weighted by the stage plan (STAGES_BY_ID): what is left to queue counts zero."""
        weights = [pipeline.STAGES_BY_ID[job.stage].weight if job.stage in pipeline.STAGES_BY_ID else 1.0
                   for job in self.jobs]
        weights += [pipeline.STAGES_BY_ID[stage].weight for stage in (*self.pending_stages, *self.expected_stages)]
        total = sum(weights) or 1.0
        done = sum(weight * (job.overall_fraction() or 0.0) for weight, job in zip(weights, self.jobs, strict=False))
        return done / total

    def elapsed(self, now: float) -> float | None:
        return elapsed_of(self.jobs, self.is_active, now)

    def remaining(self, now: float) -> float | None:
        """Time left, while something can still advance: a failed step with nothing running has no estimate (what is
        queued waits for the retry)."""
        if not self.is_active:
            return None
        is_running = any(job.status == JobStatus.RUNNING for job in self.jobs)
        if not is_running and self.failed_row() is not None:
            return None
        return self.throughput.remaining(now)
