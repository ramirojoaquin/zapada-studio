"""Background job queue: each pipeline step runs as a subprocess of the CLI (`python -m zapada <step>`, QProcess).

Progress arrives through the zapada.progress protocol (docs/formats.md): the job's plan of steps and, per step, start,
measured progress, end, skip or failure. This module holds the model (Job, StepProgress, JobGroup), pure and testable
without processes, and the queue that feeds it. Protocol lines never go to the log: the log is the program's own
output.

The queue lives in the UI thread, so it never waits on the machine there: reading the free memory (nvidia-smi, psutil),
sampling what each running step uses and storing the learned peaks all run on the background pool, and their results
come back to the UI thread.
"""
from __future__ import annotations

import functools
import itertools
import logging
import os
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

import soundfile
from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTemporaryDir, QTimer, Signal

from zapada.app.tasks.job_log import JobLogFile
from zapada.app.ui.live_text import translate
from zapada.app.ui.workers import KeyedTasks, LatestTask
from zapada.errors import (
    DISK_FULL,
    EXIT_OUT_OF_MEMORY,
    GPU_OUT_OF_MEMORY,
    NO_ERROR,
    RAM_OUT_OF_MEMORY,
    UNEXPECTED_ERROR,
    ErrorInfo,
)
from zapada.progress import FOUND_SUBJECT, ProtocolError, parse_line
from zapada.runtime import (
    device,
    engine_options,
    engines,
    locations,
    observed_costs,
    processes,
    resource_budget,
    step_temp,
)
from zapada.transcription import tracks_transcription
from zapada.transcription.track_notes import (
    CHOICE_USER,
    backup_track_outputs,
    requested_engines,
    track_argument,
    transcription_resource,
)
from zapada.transcription.track_notes import build_arguments as track_arguments
from zapada.works import step_versions
from zapada.works.pipeline import (
    AUDIO_MILESTONE,
    SEPARATION_STAGES,
    STAGES_BY_ID,
    TRACKS_TRANSCRIPTION_STAGE,
    TRANSCRIPTION_STAGES,
    Resource,
    dependent_stages,
    find_stage,
    prerequisite_stages,
)
from zapada.works.stages import FETCH_STAGE, TRACK_TRANSCRIPTION_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# The command that runs a step: the CLI of this same Python (`zapada-studio <step>`); the job's arguments follow it.
RUN_COMMAND = list(engines.CLI_PROGRAM)
LOG_LIMIT_CHARACTERS = 200_000
THROUGHPUT_WINDOW_SECONDS = 30.0
# A running step that sends nothing (no progress event and no output) for this long is "still working, no news": the
# slowest block of the Mega measured on a CPU (20 s of audio on 4 threads) took 90 s, so 120 s does not flag a slow
# but healthy step and still tells the person within two minutes that nothing arrived.
STALL_THRESHOLD_SECONDS = 120.0
MIN_THROUGHPUT_SPAN_SECONDS = 3.0
# How often the memory of each running AI step is measured (to learn its real peak on this machine).
USAGE_SAMPLE_MILLISECONDS = 1500
# A cancelled step is asked to stop (SIGTERM, CTRL_BREAK on Windows; the CLI forwards it to its engine and waits);
# one still alive after this long is killed with its whole tree, so a stuck engine never keeps its place in the queue.
CANCEL_KILL_MILLISECONDS = int(processes.STOP_GRACE_SECONDS * 1000)
# A step that ran out of memory waits for the machine to have its peak free, looking every MEMORY_POLL_MILLISECONDS
# (another program can free it at any time, without any event of the queue). After MEMORY_WAIT_SECONDS without
# fitting it starts anyway: if it runs out again it goes on to its next lighter way, so a wait never lasts forever.
MEMORY_POLL_MILLISECONDS = 5000
MEMORY_WAIT_SECONDS = 600.0
# What a scheduling pass sees while its machine reading has not arrived: no room for anything, so nothing that
# depends on the reading starts on a guess.
UNREAD_MACHINE = resource_budget.Machine(free_vram_mb=None, free_ram_mb=0, physical_cores=0)


def normalized_root(root: Path | None) -> Path | None:
    """A work folder as the queue keeps and compares it: absolute and with its links resolved. The library and an open
    work can reach the same folder by different paths (a symbolic link), and both must see that work's jobs."""
    return None if root is None else Path(root).resolve()


class JobStatus(Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    # A step the import holds until the person answers a question (the drums: drum kit or percussion?).
    WAITING = "waiting"


ACTIVE_STATUSES = (JobStatus.QUEUED, JobStatus.RUNNING)
FINISHED_STEP_STATUSES = (StepStatus.DONE, StepStatus.SKIPPED)


@dataclass
class StepProgress:
    """One step of a job's plan with its last reported progress (times in monotonic seconds)."""

    id: str
    weight: float = 1.0
    group: str = ""
    status: StepStatus = StepStatus.PENDING
    done: float | None = None
    total: float | None = None
    unit: str = ""
    rate: float | None = None
    remaining: float | None = None
    reported_at: float | None = None
    error: ErrorInfo = NO_ERROR
    # Why an optional step was skipped instead of done (a `skip` event with an error); empty when it was already done.
    skip_reason: ErrorInfo = NO_ERROR
    # A `skip` event marked `up_to_date`: nothing to redo because the output is current. It reads as done, with the
    # seconds the earlier run took (`earlier_seconds`) when its process knew them.
    is_up_to_date: bool = False
    earlier_seconds: float | None = None
    started_at: float | None = None
    finished_at: float | None = None
    device: str = ""
    # It would run on the graphics card and runs on the processor instead (the `fallback` of the `device` event).
    is_fallback: bool = False
    # Last `subject` event of the step without `event` or `step`: which instruments or heads it extracts, or which
    # instrument it reads.
    subject: dict = field(default_factory=dict)
    # Last `phase` event (`{phase, detail}`) while the step is in it: what it is doing in a stretch that may go quiet.
    # A progress, a restart or the end of the step clears it.
    phase: dict = field(default_factory=dict)
    # The subjects it finished before the current one (each earlier `subject` event), in order.
    finished_subjects: list[dict] = field(default_factory=list)
    # Last `found` subject (what the Mega found so far, apart from what it works on) and the items of the one before
    # it, to tell whether the last pass found anything new.
    found: dict = field(default_factory=dict)
    found_earlier: list[str] = field(default_factory=list)

    @property
    def fraction(self) -> float | None:
        """0 to 1 if the step knows its total; None if it is indeterminate (a fraction is never made up)."""
        if self.status in FINISHED_STEP_STATUSES:
            return 1.0
        if self.done is None or not self.total:
            return None
        return max(0.0, min(1.0, self.done / self.total))

    def duration(self, now: float) -> float | None:
        if self.started_at is None:
            return None
        return (self.finished_at if self.finished_at is not None else now) - self.started_at

    def remaining_at(self, now: float) -> float | None:
        """What the CLI reported, minus the time since that report."""
        if self.remaining is None or self.reported_at is None:
            return None
        return max(0.0, self.remaining - (now - self.reported_at))


class ThroughputWindow:
    """Overall fraction measured over the last THROUGHPUT_WINDOW_SECONDS: its slope gives the remaining time."""

    def __init__(self) -> None:
        self.samples: deque[tuple[float, float]] = deque()

    def add(self, now: float, fraction: float | None) -> None:
        if fraction is None:
            return
        self.samples.append((now, fraction))
        while self.samples and now - self.samples[0][0] > THROUGHPUT_WINDOW_SECONDS:
            self.samples.popleft()

    def remaining(self, now: float) -> float | None:
        if len(self.samples) < 2:
            return None
        (first_time, first_fraction), (last_time, last_fraction) = self.samples[0], self.samples[-1]
        span = last_time - first_time
        if span < MIN_THROUGHPUT_SPAN_SECONDS or last_fraction <= first_fraction:
            return None
        slope = (last_fraction - first_fraction) / span
        return max(0.0, (1.0 - last_fraction) / slope - (now - last_time))


@dataclass
class Job:
    id: int
    label: str
    arguments: list[str]
    work_root: Path | None = None
    stage: str = ""
    group_id: int | None = None
    before_start: Callable[[Job], None] | None = field(default=None, repr=False)
    work_title: str = ""
    status: JobStatus = JobStatus.QUEUED
    steps: list[StepProgress] = field(default_factory=list)
    log: str = ""
    # The readable log kept on disk, one per job across its retries (None if it could not be created).
    log_file: JobLogFile | None = field(default=None, repr=False)
    error: ErrorInfo = NO_ERROR
    # The error the process reported outside any step (`error` event of the protocol), if any.
    process_error: ErrorInfo = NO_ERROR
    exit_code: int | None = None
    started_at: float | None = None
    finished_at: float | None = None
    finished_wall: datetime | None = None
    throughput: ThroughputWindow = field(default_factory=ThroughputWindow, repr=False)
    milestones: list[str] = field(default_factory=list)
    is_cpu_transcription: bool = False
    # Heads per pass the Mega runs with (its cost in the queue depends on them).
    mega_pass_size: int = resource_budget.MEGA_BASE_PASS_SIZE
    # Another AI step was on the GPU while this one ran: if it runs out of memory, retrying it alone is worth it.
    has_gpu_neighbors: bool = False
    # Retry alone after running out of GPU memory: it is the only AI step running while it runs.
    is_exclusive: bool = False
    # It runs the memory-saving way (half precision, small batches): the automatic retry after a real out-of-memory
    # error
    # of the GPU, or the app's fast quality.
    is_reduced: bool = False
    # The most heads per pass the Mega may take (the retry after an out-of-memory error halves it); None for no limit.
    mega_pass_limit: int | None = None
    # The file where the queue raises the Mega's heads per pass while it runs (automatic mode on the GPU), or None.
    mega_allowance_file: Path | None = None
    # The step's own temporary folder on disk (zapada.runtime.step_temp), used while it runs when the system's one has
    # no room: the queue decides it when the step starts, or after a `disk-full` failure.
    temp_folder: Path | None = None
    has_retried_on_app_temp: bool = False
    must_use_app_temp: bool = False
    # The automatic retry at a smaller size was already used.
    has_retried_smaller: bool = False
    # The person asked to run this step on the processor ("Run this step on the CPU (slower)").
    is_forced_cpu: bool = False
    # transcribe-tracks: what the parts it would transcribe compete for (tracks_transcription.parts_resource), read
    # from the work at each scheduling pass while it waits and kept once it starts; None before the first reading.
    parts_resource: Resource | None = None
    # Own VRAM and RAM peak (MB) sampled while it ran, and the last sample (None until the first one).
    peak_vram_mb: int = 0
    peak_ram_mb: int = 0
    used_vram_mb: int | None = None
    used_ram_mb: int | None = None
    # Times it ran out of memory (GPU or RAM): each one moves it to its next way (see JobQueue._retry_out_of_memory).
    memory_failures: int = 0
    # It ran out of memory and waits in the queue until the machine has its peak free (the row says "Waiting for
    # memory"); since when (queue clock).
    is_waiting_for_memory: bool = False
    memory_wait_since: float | None = None
    # The current wait was already logged (once per wait, with the memory it saw).
    has_logged_memory_wait: bool = False
    # The free memory the queue saw when it started this attempt (None in manual mode, which does not read it).
    start_machine: resource_budget.Machine | None = None
    # The user cancelled it while it ran: it stays RUNNING (holding its resources) until its process really ends.
    is_cancel_requested: bool = False
    # When the process last sent anything (a progress event or an output line); None until it starts.
    last_news_at: float | None = None

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    def step(self, step_id: str) -> StepProgress | None:
        return next((step for step in self.steps if step.id == step_id), None)

    def widest_mega_pass(self) -> int:
        """The widest pass the Mega really ran (its `heads` subjects), or the size it started with if it named none."""
        step = self.step(resource_budget.MEGA_STAGE)
        subjects = [] if step is None else [*step.finished_subjects, step.subject]
        widths = [len(subject.get("items", [])) for subject in subjects if subject.get("kind") == "heads"]
        return max(widths, default=self.mega_pass_size)

    @property
    def current_step(self) -> StepProgress | None:
        """The step in progress; with two at once (fetch downloads video and audio together), the last one started."""
        running = [step for step in self.steps if step.status == StepStatus.RUNNING]
        return max(running, key=lambda step: step.started_at or 0.0) if running else None

    @property
    def failed_step(self) -> StepProgress | None:
        return next((step for step in self.steps if step.status == StepStatus.FAILED), None)

    def overall_fraction(self) -> float | None:
        """Average weighted by the plan: done and skipped steps count whole, the running one its fraction, and an
        indeterminate one zero. Without a plan there is no fraction, except for a job that finished well."""
        if self.status == JobStatus.DONE:
            return 1.0
        total_weight = sum(step.weight for step in self.steps)
        if total_weight <= 0:
            return None
        done_weight = sum(step.weight * (step.fraction or 0.0) for step in self.steps)
        return done_weight / total_weight

    def seconds_without_news(self, now: float) -> float | None:
        """For a running job, how long its process has sent nothing; None if it is not running."""
        if self.status != JobStatus.RUNNING:
            return None
        since = self.last_news_at if self.last_news_at is not None else self.started_at
        return None if since is None else max(0.0, now - since)

    def is_stalled(self, now: float) -> bool:
        """It is running and has sent nothing for STALL_THRESHOLD_SECONDS (it may be a slow step, not a stuck one)."""
        silent = self.seconds_without_news(now)
        return silent is not None and silent >= STALL_THRESHOLD_SECONDS and not self.is_cancel_requested

    def elapsed(self, now: float) -> float | None:
        if self.started_at is None:
            return None
        return (self.finished_at if self.finished_at is not None else now) - self.started_at

    def remaining(self, now: float) -> float | None:
        """Measured, never estimated in advance: with only the last step ahead, the remaining time the CLI reports;
        with more ahead, the slope of the overall bar over the THROUGHPUT_WINDOW_SECONDS window."""
        if self.status != JobStatus.RUNNING:
            return None
        has_pending = any(step.status == StepStatus.PENDING for step in self.steps)
        current = self.current_step
        if not has_pending and current is not None:
            return current.remaining_at(now)
        return self.throughput.remaining(now)


def elapsed_of(jobs: list[Job], is_active: bool, now: float) -> float | None:
    """From the first start to the last end of `jobs` (until `now` while still active); None if none started."""
    starts = [job.started_at for job in jobs if job.started_at is not None]
    if not starts:
        return None
    ends = [job.finished_at for job in jobs if job.finished_at is not None]
    end = now if is_active or not ends else max(ends)
    return end - min(starts)


@dataclass
class JobGroup:
    """Several steps of one work queued together ("run what is missing"): one overall bar across all of them."""

    id: int
    label: str
    work_root: Path
    jobs: list[Job] = field(default_factory=list)
    throughput: ThroughputWindow = field(default_factory=ThroughputWindow, repr=False)

    @property
    def status(self) -> JobStatus:
        statuses = {job.status for job in self.jobs}
        if JobStatus.RUNNING in statuses:
            return JobStatus.RUNNING
        if JobStatus.QUEUED in statuses:
            return JobStatus.QUEUED
        for status in (JobStatus.FAILED, JobStatus.CANCELLED):
            if status in statuses:
                return status
        return JobStatus.DONE

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    def overall_fraction(self) -> float:
        weights = [STAGES_BY_ID[job.stage].weight if job.stage in STAGES_BY_ID else 1.0 for job in self.jobs]
        total = sum(weights) or 1.0
        return sum(weight * (job.overall_fraction() or 0.0)
                   for weight, job in zip(weights, self.jobs, strict=False)) / total

    def elapsed(self, now: float) -> float | None:
        return elapsed_of(self.jobs, self.is_active, now)

    def remaining(self, now: float) -> float | None:
        if self.status != JobStatus.RUNNING:
            return None
        unfinished = [job for job in self.jobs if job.is_active]
        if len(unfinished) == 1:
            return unfinished[0].remaining(now)
        return self.throughput.remaining(now)


def apply_event(job: Job, event: dict, now: float) -> None:
    """Applies a protocol event to the job's model. A step that was not in the plan is appended."""
    kind = event["event"]
    if kind == "plan":
        job.steps = [StepProgress(str(step["id"]), float(step.get("weight", 1.0)), str(step.get("group", "")))
                     for step in event["steps"]]
        return
    if kind == "ready":
        if event["milestone"] not in job.milestones:
            job.milestones.append(event["milestone"])
        return
    if kind == "error":
        job.process_error = ErrorInfo.from_payload(event["error"])
        return
    step = job.step(event["step"])
    if step is None:
        step = StepProgress(event["step"])
        job.steps.append(step)
    if kind == "device":
        step.device = str(event["device"])
        step.is_fallback = bool(event.get("fallback", False))
        return
    if kind == "subject":
        subject = {key: value for key, value in event.items() if key not in ("event", "step")}
        if subject["kind"] == FOUND_SUBJECT:
            step.found_earlier = list(step.found.get("items", []))
            step.found = subject
            return
        if step.subject and step.subject != subject:
            step.finished_subjects.append(step.subject)
        step.subject = subject
        return
    if kind == "phase":
        step.phase = {"phase": str(event["phase"]), "detail": dict(event.get("detail") or {})}
        return
    if kind in ("start", "progress", "done", "skip", "fail"):
        step.phase = {}
    if kind == "start":
        step.status, step.started_at, step.finished_at = StepStatus.RUNNING, now, None
        step.done = step.total = step.rate = step.remaining = None
        step.error = step.skip_reason = NO_ERROR
        step.is_up_to_date, step.earlier_seconds = False, None
    elif kind == "progress":
        if step.status == StepStatus.PENDING:
            step.status, step.started_at = StepStatus.RUNNING, now
        step.done, step.total, step.unit = float(event["done"]), event.get("total"), str(event["unit"])
        step.rate, step.remaining, step.reported_at = event.get("rate"), event.get("remaining"), now
    elif kind in ("done", "skip"):
        step.status = StepStatus.DONE if kind == "done" else StepStatus.SKIPPED
        step.finished_at = now
        if step.started_at is None:
            step.started_at = now
        if kind == "done" and step.total is not None:
            step.done = step.total
        if kind == "skip":
            # A step that failed and was then skipped (an optional one) is not a failure.
            step.error = NO_ERROR
            step.skip_reason = ErrorInfo.from_payload(event.get("error"))
            step.is_up_to_date = bool(event.get("up_to_date"))
            step.earlier_seconds = float(event["seconds"]) if event.get("seconds") is not None else None
    elif kind == "fail":
        step.status, step.finished_at = StepStatus.FAILED, now
        step.error = ErrorInfo.from_payload(event.get("error"))
        if step.started_at is None:
            step.started_at = now
    job.throughput.add(now, job.overall_fraction())


def settle_steps(job: Job, now: float) -> None:
    """When the process ends, the steps that were still running. If the job went well, they finished; if it was
    cancelled, they are cancelled. If it failed, a step that reported its own failure is the cause and the ones running
    beside it are cancelled (with no error of their own they cannot be shown in red); if none reported (the process
    died), the first one running fails with the job's error and the rest are cancelled."""
    has_reported_failure = job.failed_step is not None
    for step in job.steps:
        if step.status != StepStatus.RUNNING:
            continue
        if job.status == JobStatus.DONE:
            step.status = StepStatus.DONE
        elif job.status == JobStatus.FAILED and not has_reported_failure:
            step.status, step.error = StepStatus.FAILED, job.error
            has_reported_failure = True
        else:
            step.status = StepStatus.CANCELLED
        step.finished_at = now


@dataclass(frozen=True)
class JobRequest:
    label: str
    arguments: list[str]
    stage: str = ""
    before_start: Callable[[Job], None] | None = None
    work_title: str = ""
    is_forced_cpu: bool = False


def jobs_conflict(earlier: Job, later: Job) -> bool:
    """Whether `later` must wait for `earlier` (same work, `earlier` active and ahead in the queue): same step, one
    needs the other, or `earlier` brings a later piece of what `later` reads (`Stage.runs_after`: the chords wait for
    "other", the sections for the lyrics). Exception: what only needs the audio does not wait for the fetch once it
    announced that the audio is ready ("audio" milestone), because it runs on audio.wav and needs nothing else from
    the import."""
    if earlier.stage == later.stage:
        return True
    later_stage = find_stage(later.stage)
    if later_stage is not None and earlier.stage in later_stage.runs_after:
        return True
    if later_stage is not None and earlier.stage in prerequisite_stages(later.stage):
        is_audio_only = later_stage.needs_only_audio and earlier.stage == FETCH_STAGE
        return not (is_audio_only and AUDIO_MILESTONE in earlier.milestones)
    return later.stage in prerequisite_stages(earlier.stage)


def kill_step_tree(process: QProcess) -> None:
    """The last resort of a cancel: the step and every process it started, at any depth, are killed (a plain
    QProcess.kill would leave the engine of the step running on the GPU)."""
    pid = process.processId()
    if pid:
        killed = processes.force_stop_tree(pid)
        logger.warning("Step %s ignored the cancel: killed %s and the processes it started %s", process.objectName(),
                       pid, killed)
    process.kill()


def process_name(job: Job) -> str:
    """The object name of a job's QProcess: it identifies the process in logs and lets tests find it."""
    return f"job-{job.id}"


class PassReading:
    """The machine reading one scheduling pass decides with, or none yet. Reading the machine takes tens of
    milliseconds (nvidia-smi), so it never happens in the UI thread: a pass that needs a reading it does not have
    starts nothing that depends on it and asks for one, and its arrival runs the pass again. The peaks observed on
    this machine are read from disk once per pass, the first time a cost needs them."""

    def __init__(self, machine: resource_budget.Machine | None) -> None:
        self.machine = machine
        self.is_missing = False
        self._peaks: Mapping[str, observed_costs.ObservedPeak] | None = None

    def observed_peaks(self) -> Mapping[str, observed_costs.ObservedPeak]:
        if self._peaks is None:
            self._peaks = observed_costs.read_observed_peaks()
        return self._peaks

    def read(self) -> resource_budget.Machine:
        if self.machine is None:
            self.is_missing = True
            return UNREAD_MACHINE
        return self.machine


@dataclass(frozen=True)
class LaunchSizes:
    """How wide a step runs, decided when it starts: the Mega's heads per pass and the CPU parts of transcribe-tracks
    (environment variables of the process)."""

    environment: dict[str, str]
    mega_pass_size: int = resource_budget.MEGA_BASE_PASS_SIZE


def read_usage_by_job(read_step_usage: Callable[[int], tuple[int, int]],
                      pids_by_job: dict[int, int]) -> dict[int, tuple[int, int]]:
    """Own VRAM and RAM (MB) of each running step, by job id. Runs on the background pool."""
    return {job_id: read_step_usage(pid) for job_id, pid in pids_by_job.items()}


def record_learned_peak(record_peak: Callable[..., None], stage: str, vram_mb: int, ram_mb: int,
                        paths: WorkPaths) -> None:
    """Stores a step's observed peak with the length of its audio. Runs on the background pool: it reads the audio
    header and takes a file lock shared with other sessions."""
    try:
        record_peak(stage, vram_mb, ram_mb, read_audio_seconds(paths))
    except OSError as error:
        logger.warning("Could not store the observed peak of %s for %s: %s", stage, paths.root, error)


class JobQueue(QObject):
    """Runs the jobs in arrival order, several at once depending on the resource each step uses.

    Rules (docs/app.md): it starts the steps that fit in the resource budget (zapada.runtime.resource_budget; in manual
    mode, fixed AI and CPU slots); a step waits for the active ones of its own work that are the same step or its
    prerequisites (see `jobs_conflict`), and a transcription on the AI resource waits for the separation of its work
    (see `_is_held_for_separation`). Jobs without a work run one at a time. `job_changed` is emitted at most once
    per read of the process even if several events arrive together; `job_milestone` announces a protocol milestone
    (the audio of a fetch is ready). A cancelled running job keeps its place until its process ends (see `cancel`).
    """

    job_added = Signal(object)
    job_changed = Signal(object)
    job_finished = Signal(object)
    job_milestone = Signal(object, str)
    log_appended = Signal(object, str)

    def __init__(self, parent: QObject | None = None, clock: Callable[[], float] = time.monotonic,
                 device_preference: Callable[[], str] = lambda: device.AUTO,
                 engine_environment: Callable[[], Mapping[str, str]] = dict,
                 has_gpu: Callable[[], bool] = device.has_gpu_driver,
                 parallel_setting: Callable[[],
                                            resource_budget.ParallelSetting] = lambda: resource_budget.MANUAL_DEFAULT,
                 read_machine: Callable[[], resource_budget.Machine] = resource_budget.read_machine,
                 read_step_usage: Callable[[int], tuple[int, int]] = resource_budget.read_step_usage,
                 record_peak: Callable[..., None] = observed_costs.record_observed_peak,
                 create_process: Callable[[QObject], QProcess] = QProcess,
                 logs_dir: Callable[[], Path] | None = None,
                 read_parts_resource: Callable[[Path, bool], Resource] = lambda root, is_redo:
                 tracks_transcription.parts_resource(WorkPaths(root), is_redo)) -> None:
        super().__init__(parent)
        self.clock = clock
        self.read_parts_resource = read_parts_resource
        self.logs_dir = logs_dir or locations.logs_dir
        self.parallel_setting = parallel_setting
        self.read_machine = read_machine
        self.read_step_usage = read_step_usage
        self.record_peak = record_peak
        self.create_process = create_process
        self.device_preference = lambda: device.merge_preference(device_preference())
        self.engine_environment = engine_environment
        self._read_has_gpu = has_gpu
        self._has_gpu: bool | None = None
        self.jobs: list[Job] = []
        self.groups: dict[int, JobGroup] = {}
        self._job_ids = itertools.count(1)
        self._group_ids = itertools.count(1)
        self._processes: dict[int, QProcess] = {}
        self._jobs_by_process: dict[str, Job] = {}
        self._pending_text: dict[int, str] = {}
        self._is_scheduling = False
        # The machine reading that arrived for the next scheduling pass (consumed by it).
        self._machine: resource_budget.Machine | None = None
        self._machine_task = LatestTask("read the free memory for the job queue", self)
        self._machine_task.finished.connect(self._on_machine_read)
        self._machine_task.failed.connect(self._on_machine_read_failed)
        self._usage_task = LatestTask("measure the memory of the running AI steps", self)
        self._usage_task.finished.connect(self._apply_usage)
        self._peak_tasks = KeyedTasks("store the observed peak of a step", self)
        self._usage_timer = QTimer(self)
        self._usage_timer.setInterval(USAGE_SAMPLE_MILLISECONDS)
        self._usage_timer.timeout.connect(self._sample_usage)
        # While a step waits for memory, the queue looks again on its own: other programs free it without telling.
        self._memory_timer = QTimer(self)
        self._memory_timer.setInterval(MEMORY_POLL_MILLISECONDS)
        self._memory_timer.timeout.connect(self._schedule)
        # The open work goes first among what waits in the queue; what already runs is not interrupted.
        self.priority_root: Path | None = None
        # Where the running Megas' ceiling files live (created with the first one) and whether an AI step gave GPU
        # memory back since the last look, which is when a running Mega may widen.
        self._allowance_dir: QTemporaryDir | None = None
        self._has_gpu_memory_returned = False
        step_temp.remove_stale()

    @property
    def is_reading_machine(self) -> bool:
        """A machine reading is on its way: the pass that needs it runs when it arrives."""
        return self._machine_task.is_running

    def has_gpu(self) -> bool:
        """Whether the machine has the GPU the installed torch can use. It does not change while the app runs and
        probing it scans the installed packages, so it is read once."""
        if self._has_gpu is None:
            self._has_gpu = self._read_has_gpu()
        return self._has_gpu

    def set_priority_root(self, root: Path | None) -> None:
        root = normalized_root(root)
        if root != self.priority_root:
            self.priority_root = root
            self._schedule()

    def enqueue(self, label: str, arguments: list[str], work_root: Path | None = None, stage: str = "",
                before_start: Callable[[Job], None] | None = None, work_title: str = "",
                is_forced_cpu: bool = False) -> Job:
        job = self._add(JobRequest(label, arguments, stage, before_start, work_title, is_forced_cpu), work_root, None)
        self.job_added.emit(job)
        self._schedule()
        return job

    def enqueue_group(self, label: str, work_root: Path, requests: list[JobRequest]) -> JobGroup:
        """job_added goes out only with the whole group, so whoever listens already sees all its jobs."""
        group = JobGroup(next(self._group_ids), label, normalized_root(work_root))
        self.groups[group.id] = group
        group.jobs = [self._add(request, work_root, group.id) for request in requests]
        for job in group.jobs:
            self.job_added.emit(job)
        self._schedule()
        return group

    def _add(self, request: JobRequest, work_root: Path | None, group_id: int | None) -> Job:
        stage = request.stage or (request.arguments[0] if request.arguments else "")
        job = Job(next(self._job_ids), request.label, list(request.arguments), normalized_root(work_root), stage,
                  group_id, request.before_start, request.work_title)
        job.is_forced_cpu = request.is_forced_cpu
        self.jobs.append(job)
        return job

    def group_of(self, job: Job) -> JobGroup | None:
        return None if job.group_id is None else self.groups.get(job.group_id)

    def has_active_jobs(self, work_root: Path | None = None) -> bool:
        root = normalized_root(work_root)
        return any(job.is_active and (root is None or job.work_root == root) for job in self.jobs)

    def active_job(self, work_root: Path, stage: str) -> Job | None:
        root = normalized_root(work_root)
        return next((job for job in self.jobs if job.is_active and job.work_root == root and job.stage == stage), None)

    def last_job(self, work_root: Path, stage: str) -> Job | None:
        root = normalized_root(work_root)
        return next((job for job in reversed(self.jobs) if job.work_root == root and job.stage == stage), None)

    def enqueue_track_transcription(self, work_root: Path, track: str, instrument_id: str, part_name: str,
                                    work_title: str = "", engine: str | None = None,
                                    instrument_choice: str = CHOICE_USER) -> Job:
        """Queues the transcription of one track (Part menu) with the chosen instrument and, when asked, one engine
        picked by name (the viewer's Engine; without it, every candidate engine and the automatic choice); before
        starting it copies to backups/ the notes and candidates it will replace. `part_name` is the name of the part
        the user sees."""
        label = translate("Jobs", "Transcribe the part: {part}").format(part=part_name)
        arguments = track_arguments(work_root, track, instrument_id, engine, instrument_choice)
        replaced = requested_engines(arguments)
        return self.enqueue(label, arguments, work_root, TRACK_TRANSCRIPTION_STAGE,
                            lambda _job: backup_track_outputs(WorkPaths(work_root), track, engines=replaced),
                            work_title)

    def active_track_job(self, work_root: Path, track: str, stage: str = TRACK_TRANSCRIPTION_STAGE) -> Job | None:
        """The queued or running job of that per-track step (transcribing it, by default) for that track of the work,
        if any."""
        root = normalized_root(work_root)
        return next((job for job in self.jobs if job.is_active and job.work_root == root
                     and job.stage == stage and track_argument(job.arguments) == track), None)

    def last_track_job(self, work_root: Path, track: str, stage: str = TRACK_TRANSCRIPTION_STAGE) -> Job | None:
        """The last job of the session of that per-track step (transcribing it, by default) for that track of the
        work, however it ended."""
        root = normalized_root(work_root)
        return next((job for job in reversed(self.jobs) if job.work_root == root
                     and job.stage == stage and track_argument(job.arguments) == track), None)

    def active_stages(self, work_root: Path) -> set[str]:
        root = normalized_root(work_root)
        return {job.stage for job in self.jobs if job.is_active and job.work_root == root}

    def running_jobs(self) -> list[Job]:
        return [job for job in self.jobs if job.status == JobStatus.RUNNING]

    def cancel(self, job: Job) -> None:
        """A queued job is cancelled at once. A running one gets SIGTERM and stays RUNNING, with
        `is_cancel_requested`, until its process really ends: until then it still holds its GPU memory, so the next
        step must not start in its place. If it is still alive after CANCEL_KILL_MILLISECONDS it is killed with every
        process it started (an engine, ffmpeg, MuseScore). In a
        group, what needed the cancelled step does not run (see `_cancel_dependents`)."""
        if job.status == JobStatus.QUEUED:
            job.status, job.is_waiting_for_memory = JobStatus.CANCELLED, False
            job.finished_at, job.finished_wall = self.clock(), datetime.now()
            if job.log_file is not None:
                job.log_file.finished(job.status.value, None, job.error)
            self.job_changed.emit(job)
            self.job_finished.emit(job)
            self._cancel_dependents(job)
        elif job.status == JobStatus.RUNNING and not job.is_cancel_requested and job.id in self._processes:
            job.is_cancel_requested = True
            process = self._processes[job.id]
            # First the channel that needs no console (the step reads its stdin, see processes), then the signal.
            process.closeWriteChannel()
            if not processes.request_stop(process.processId()):
                process.terminate()
            kill_timer = QTimer(process)
            kill_timer.setSingleShot(True)
            kill_timer.timeout.connect(functools.partial(kill_step_tree, process))
            kill_timer.start(CANCEL_KILL_MILLISECONDS)
            self.job_changed.emit(job)

    def cancel_all(self) -> None:
        for job in list(self.jobs):
            self.cancel(job)

    def _resource_of(self, job: Job) -> Resource:
        """The step's resource; for transcribe-track it depends on the instrument's engine
        (track_notes.ENGINE_RESOURCES) and for transcribe-tracks on the engines of the parts it would transcribe
        (`Job.parts_resource`)."""
        if job.stage == TRACK_TRANSCRIPTION_STAGE:
            return transcription_resource(job.arguments)
        if job.stage == TRACKS_TRANSCRIPTION_STAGE and job.parts_resource is not None:
            return job.parts_resource
        stage = STAGES_BY_ID.get(job.stage)
        return stage.resource if stage is not None else Resource.CPU

    def _is_cpu_transcription(self, job: Job, preference: str) -> bool:
        """An AI step (the queue's GPU resource) that will run on the CPU: no GPU, or "CPU only"."""
        return self._resource_of(job) == Resource.GPU and (
            job.is_forced_cpu or device.resolves_to_cpu(preference, self.has_gpu()))

    def _cost_of(self, job: Job, reading: PassReading) -> tuple[resource_budget.StepCost, bool]:
        """What the step asks of the machine, and whether it is an AI step (the queue's GPU resource)."""
        is_gpu_resource = self._resource_of(job) == Resource.GPU
        is_on_cpu = self._is_cpu_transcription(job, self.device_preference())
        cost = resource_budget.step_cost(job.stage, is_gpu_resource, is_on_cpu, job.mega_pass_size,
                                         reading.observed_peaks() if is_gpu_resource and not is_on_cpu else None,
                                         self._is_reduced(job))
        limit = engine_options.read_thread_limit(self.engine_environment())
        if is_on_cpu and limit is not None and cost.cores:
            cost = replace(cost, cores=limit)
        return cost, is_gpu_resource

    def _is_reduced(self, job: Job) -> bool:
        """Whether the step runs the memory-saving way: it was retried that way, or the fast quality asks for it and the
        step has such a way (the Mega only narrows its pass)."""
        if job.is_reduced:
            return True
        return (job.stage != resource_budget.MEGA_STAGE and resource_budget.reduced_vram_mb(job.stage) is not None
                and engine_options.wants_reduced_memory(self.engine_environment()))

    def _running_steps(self, running: list[Job], reading: PassReading) -> list[resource_budget.RunningStep]:
        """Each running step with its expected peak (its cost, or the higher peak it already showed in this run) and
        its last sampled use, so the budget keeps the rest of the peak reserved for the whole run."""
        now = self.clock()
        steps = []
        for other in running:
            cost, is_gpu_resource = self._cost_of(other, reading)
            peak = replace(cost, vram_mb=max(cost.vram_mb, other.peak_vram_mb),
                           ram_mb=max(cost.ram_mb, other.peak_ram_mb))
            steps.append(resource_budget.RunningStep(peak, is_gpu_resource, now - (other.started_at or now),
                                                     other.used_vram_mb, other.used_ram_mb))
        return steps

    def _is_gpu_job(self, job: Job) -> bool:
        return self._resource_of(job) == Resource.GPU

    def _is_held_for_exclusive(self, job: Job, running: list[Job]) -> bool:
        """A retry alone waits until no other AI step is running, and while it runs no other AI step starts; the AI
        steps behind it in the queue wait for it to finish, so it never loses its turn."""
        if not self._is_gpu_job(job):
            return False
        gpu_running = [other for other in running if self._is_gpu_job(other)]
        if job.is_exclusive:
            return bool(gpu_running)
        position = self.jobs.index(job)
        return any(other.is_exclusive for other in gpu_running) or any(
            other.is_exclusive and other.status == JobStatus.QUEUED for other in self.jobs[:position])

    def _is_held_for_memory(self, job: Job) -> bool:
        """A step behind one of its resource that waits for memory does not take that memory first: it waits too."""
        position = self.jobs.index(job)
        return any(other.is_waiting_for_memory and other.status == JobStatus.QUEUED
                   and self._is_gpu_job(other) == self._is_gpu_job(job) for other in self.jobs[:position])

    def _has_free_slot(self, job: Job, running: list[Job], steps: list[resource_budget.RunningStep],
                       reading: PassReading) -> bool:
        if self._is_held_for_exclusive(job, running) or self._is_held_for_memory(job):
            return False
        if not resource_budget.has_disk_room(job.stage, [other.stage for other in running]):
            return False
        if self._is_gpu_job(job) and not resource_budget.has_gpu_turn(
                job.stage, [other.stage for other in running if self._is_gpu_job(other)]):
            return False
        cost, is_gpu_resource = self._cost_of(job, reading)
        is_waiting = job.is_waiting_for_memory and not self._has_waited_too_long(job)
        has_room = resource_budget.has_room(cost, is_gpu_resource, steps, reading.read, self.parallel_setting(),
                                            any(other.is_cpu_transcription for other in running), is_waiting)
        if is_waiting and not reading.is_missing and not has_room and not job.has_logged_memory_wait:
            job.has_logged_memory_wait = True
            self._log_memory(job, "waits for memory", cost, reading.read())
        return has_room

    def _has_waited_too_long(self, job: Job) -> bool:
        return job.memory_wait_since is not None and self.clock() - job.memory_wait_since >= MEMORY_WAIT_SECONDS

    def reschedule(self) -> None:
        """Looks at the queue again (the parallel jobs setting changed)."""
        self._schedule()

    def _is_blocked(self, job: Job) -> bool:
        """Waits for an earlier active job: those of the same work according to `jobs_conflict`; those without a
        work, always."""
        for earlier in self.jobs[:self.jobs.index(job)]:
            if not earlier.is_active:
                continue
            if job.work_root is None or earlier.work_root is None:
                return True
            if earlier.work_root == job.work_root and jobs_conflict(earlier, job):
                return True
        return False

    def _is_held_for_separation(self, job: Job) -> bool:
        """Separation first (docs/app.md, "Order"): a transcription on the AI resource (the lyrics, the notes) does not
        start while a separation step of its own work is running or could start (queued and not waiting for another
        job), so the separation takes the GPU first. A separation that waits for other jobs does not hold it (one that
        waits for this very transcription, a redo of its input, would otherwise never start); the first separation of
        that chain, running or ready, holds it instead. CPU steps and other works are not held."""
        if job.work_root is None or job.stage not in TRANSCRIPTION_STAGES or not self._is_gpu_job(job):
            return False
        return any(other.work_root == job.work_root and other.stage in SEPARATION_STAGES
                   and (other.status == JobStatus.RUNNING
                        or (other.status == JobStatus.QUEUED and not self._is_blocked(other)))
                   for other in self.jobs)

    def _queue_order(self) -> list[Job]:
        """Arrival order, with the jobs of the open work first (the order among the others does not change)."""
        if self.priority_root is None:
            return self.jobs
        return sorted(self.jobs, key=lambda job: job.work_root != self.priority_root)

    def _schedule(self) -> None:
        """Starts, in queue order, everything that has room in its resource and does not wait for another job.
        Reentrant: a job that fails to start calls back here and the outer loop goes on. A pass that needs a machine
        reading it does not have stops at the first job that needs it (so nothing behind it takes its place) and asks
        for one in the background; the reading's arrival runs the pass again."""
        if self._is_scheduling:
            return
        self._is_scheduling = True
        reading = PassReading(self._machine)
        self._machine = None
        self._read_parts_resources()
        try:
            while True:
                launch = self._next_launch(self.running_jobs(), reading)
                if launch is None:
                    break
                job, sizes = launch
                self._start(job, sizes, reading)
        finally:
            self._is_scheduling = False
        self._widen_running_megas(reading)
        if reading.is_missing and not self.is_reading_machine:
            self._machine_task.start(self.read_machine)
        self._watch_memory_waits()

    def _widen_running_megas(self, reading: PassReading) -> None:
        """Mid-run widening: when an AI step ended (its GPU memory is back), each running Mega that the queue started
        narrow is allowed the widest pass that now fits beside the steps still running, without the memory they still
        have committed; the engine reads it before its next pass and splits the heads it has left evenly within it,
        without reloading the model. Only after the steps that could start did (the queue order goes first). It needs
        a fresh reading: without one it waits for the pass that brings it."""
        if not self._has_gpu_memory_returned:
            return
        megas = [job for job in self.running_jobs() if job.mega_allowance_file is not None]
        if not megas:
            self._has_gpu_memory_returned = False
            return
        machine = reading.read()
        if reading.is_missing:
            return
        self._has_gpu_memory_returned = False
        for mega in megas:
            others = self._running_steps([job for job in self.running_jobs() if job is not mega], reading)
            allowed = resource_budget.running_mega_allowance(machine, others, mega.used_vram_mb,
                                                             reading.observed_peaks())
            if allowed is None or allowed <= mega.mega_pass_size:
                continue
            try:
                resource_budget.write_mega_pass_allowance(mega.mega_allowance_file, allowed)
            except OSError as error:
                logger.error("Job %s: could not raise the Mega's heads per pass in %s: %s", mega.id,
                             mega.mega_allowance_file, error)
                continue
            text = (f"Job {mega.id} ({mega.stage}) may now take up to {allowed} heads per pass (it had "
                    f"{mega.mega_pass_size}): free {describe_machine(machine)}")
            logger.info(text)
            if mega.log_file is not None:
                mega.log_file.stamped(text)
            mega.mega_pass_size = allowed

    def _can_widen_mega(self, job: Job) -> bool:
        """A Mega on the GPU in automatic mode, not alone and without a retry's limit, may widen while it runs."""
        return (job.stage == resource_budget.MEGA_STAGE and self.parallel_setting().is_automatic
                and not job.is_cpu_transcription and not job.is_exclusive and job.mega_pass_limit is None)

    def _create_allowance_file(self, job: Job) -> Path | None:
        """The ceiling file of a Mega that may widen, holding its start size; None (it then cannot widen) if it cannot
        be written."""
        if self._allowance_dir is None:
            self._allowance_dir = QTemporaryDir()
        path = Path(self._allowance_dir.path()) / f"mega-pass-ceiling-{job.id}.txt"
        try:
            if not self._allowance_dir.isValid():
                raise OSError(self._allowance_dir.errorString())
            resource_budget.write_mega_pass_allowance(path, job.mega_pass_size)
        except OSError as error:
            logger.error("Job %s: could not create the Mega's pass ceiling file %s: %s", job.id, path, error)
            return None
        return path

    def _read_parts_resources(self) -> None:
        """Reads again what each waiting transcribe-tracks would compete for: a separation that ended since the last
        pass can have given it parts (a few small files of the work, read once per pass)."""
        for job in self.jobs:
            if job.stage == TRACKS_TRANSCRIPTION_STAGE and job.status == JobStatus.QUEUED and job.work_root is not None:
                job.parts_resource = self.read_parts_resource(job.work_root, "--redo" in job.arguments)

    def _watch_memory_waits(self) -> None:
        """Keeps the memory poll running while a step waits for memory, and only then."""
        is_waiting = any(job.is_waiting_for_memory and job.status == JobStatus.QUEUED for job in self.jobs)
        if is_waiting and not self._memory_timer.isActive():
            self._memory_timer.start()
        elif not is_waiting:
            self._memory_timer.stop()

    def _next_launch(self, running: list[Job], reading: PassReading) -> tuple[Job, LaunchSizes] | None:
        """The first queued job that can start now, with the sizes it starts with; None if there is none or the
        next decision needs the machine reading that has not arrived yet."""
        steps = self._running_steps(running, reading)
        for job in self._queue_order():
            if job.status != JobStatus.QUEUED or self._is_blocked(job) or self._is_held_for_separation(job):
                continue
            if self._has_free_slot(job, running, steps, reading):
                sizes = self._launch_sizes(job, steps, reading)
                return None if reading.is_missing else (job, sizes)
            if reading.is_missing:
                return None
        return None

    def _launch_sizes(self, job: Job, steps: list[resource_budget.RunningStep], reading: PassReading) -> LaunchSizes:
        """In manual mode, fixed sizes. In automatic mode the Mega takes the heads per pass that fit in the VRAM that
        really remains (minus what the steps just started reserved; a retry alone or after running out of memory takes
        what fits down to a single head), and transcribe-tracks the CPU parts that fit in the free cores and RAM. A
        step retried the memory-saving way asks for it in its environment."""
        sizes = self._base_launch_sizes(job, steps, reading)
        if not job.is_reduced:
            return sizes
        return LaunchSizes({**sizes.environment, engine_options.MEMORY_PROFILE_ENV: engine_options.REDUCED},
                           sizes.mega_pass_size)

    def _base_launch_sizes(self, job: Job, steps: list[resource_budget.RunningStep],
                           reading: PassReading) -> LaunchSizes:
        if not self.parallel_setting().is_automatic:
            pass_size = self._limited_pass_size(job, resource_budget.MANUAL_MEGA_PASS_SIZE)
            return LaunchSizes({resource_budget.MEGA_PASS_SIZE_ENV: str(pass_size),
                                resource_budget.TRACK_PARTS_ENV: str(resource_budget.MANUAL_TRACK_PARTS),
                                **self._pass_limit_environment(job)}, pass_size)
        if job.stage == resource_budget.MEGA_STAGE:
            if self._is_cpu_transcription(job, self.device_preference()):
                return self._cpu_mega_sizes(job)
            if job.is_exclusive:
                pass_size = resource_budget.pick_mega_pass_size(reading.read().free_vram_mb, reading.observed_peaks())
            else:
                pass_size = resource_budget.mega_pass_size_for_queue(reading.read(), steps)
            pass_size = self._limited_pass_size(job, pass_size)
            return LaunchSizes({resource_budget.MEGA_PASS_SIZE_ENV: str(pass_size),
                                **self._pass_limit_environment(job)}, pass_size)
        if job.stage == TRACKS_TRANSCRIPTION_STAGE:
            base_ram_mb = resource_budget.step_cost(TRACKS_TRANSCRIPTION_STAGE, True, False,
                                                    observed=reading.observed_peaks()).ram_mb
            parts = resource_budget.pick_track_parts(reading.read(), base_ram_mb)
            return LaunchSizes({resource_budget.TRACK_PARTS_ENV: str(parts)})
        return LaunchSizes({})

    @staticmethod
    def _cpu_mega_sizes(job: Job) -> LaunchSizes:
        """On the CPU there is no VRAM to share, so the engine picks the heads per pass from the free RAM (a pass
        repeats the whole model: fewer passes is faster); the queue only passes the ceiling a failed attempt left."""
        if job.mega_pass_limit is None:
            return LaunchSizes({}, resource_budget.MEGA_BASE_PASS_SIZE)
        return LaunchSizes({resource_budget.MEGA_PASS_SIZE_ENV: str(job.mega_pass_limit),
                            resource_budget.MEGA_PASS_LIMIT_ENV: str(job.mega_pass_limit)},
                           min(resource_budget.MEGA_BASE_PASS_SIZE, job.mega_pass_limit))

    @staticmethod
    def _limited_pass_size(job: Job, pass_size: int) -> int:
        return pass_size if job.mega_pass_limit is None else min(pass_size, job.mega_pass_limit)

    @staticmethod
    def _pass_limit_environment(job: Job) -> dict[str, str]:
        """The ceiling a retry after running out of memory left: the Mega does not grow its passes above it."""
        return {} if job.mega_pass_limit is None else {resource_budget.MEGA_PASS_LIMIT_ENV: str(job.mega_pass_limit)}

    def _on_machine_read(self, machine: resource_budget.Machine) -> None:
        self._machine = machine
        self._schedule()

    def _on_machine_read_failed(self, message: str) -> None:
        """The reading is retried after a sampling interval; meanwhile only what needs no reading starts."""
        logger.error("The job queue could not read the free memory (%s); retrying in %s ms", message,
                     USAGE_SAMPLE_MILLISECONDS)
        QTimer.singleShot(USAGE_SAMPLE_MILLISECONDS, self, self._schedule)

    def _start(self, job: Job, sizes: LaunchSizes, reading: PassReading | None = None) -> None:
        reading = reading or PassReading(None)
        job.status = JobStatus.RUNNING
        job.started_at = job.last_news_at = self.clock()
        job.start_machine, job.used_vram_mb, job.used_ram_mb = reading.machine, None, None
        if job.is_waiting_for_memory:
            job.is_waiting_for_memory, job.memory_wait_since, job.has_logged_memory_wait = False, None, False
        if job.before_start is not None:
            try:
                job.before_start(job)
            except OSError as error:
                logger.error("Job %s: could not prepare it (%s): %s", job.id, job.label, error)
                job.error = ErrorInfo("backup-failed", detail=str(error))
                job.log += f"{job.error}\n"
                self._finish(job, JobStatus.FAILED, exit_code=None)
                return
        if job.stage and job.log_file is None:
            job.log_file = JobLogFile.create(self.logs_dir(), job.stage, datetime.now(), self.clock)
            if job.log_file is not None:
                job.log_file.started(job.label, job.arguments)
        process = self.create_process(self)
        process.setObjectName(process_name(job))
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUNBUFFERED", "1")
        # The step watches the app and ends with its whole tree if the app dies (zapada.runtime.processes).
        environment.insert(processes.PARENT_PID_ENV, str(os.getpid()))
        preference = device.CPU if job.is_forced_cpu else self.device_preference()
        environment.insert(device.DEVICE_ENV, preference)
        for name, value in self.engine_environment().items():
            environment.insert(name, value)
        self._choose_temp_folder(job, environment)
        if self._is_gpu_job(job):
            for other in self.running_jobs():
                if other is not job and self._is_gpu_job(other):
                    job.has_gpu_neighbors = other.has_gpu_neighbors = True
        else:
            # The CPU steps run beside the AI ones at a lower priority (zapada.runtime.device.LOW_PRIORITY_ENV).
            environment.insert(device.LOW_PRIORITY_ENV, "1")
        for name, value in sizes.environment.items():
            environment.insert(name, value)
        job.mega_pass_size = sizes.mega_pass_size
        job.is_cpu_transcription = self._is_cpu_transcription(job, preference)
        if self._can_widen_mega(job):
            job.mega_allowance_file = self._create_allowance_file(job)
            if job.mega_allowance_file is not None:
                environment.insert(resource_budget.MEGA_PASS_CEILING_FILE_ENV, str(job.mega_allowance_file))
        process.setProcessEnvironment(environment)
        self._log_memory(job, "starts", self._cost_of(job, reading)[0], reading.machine)
        # Bound methods and not closures: a closure would hold the queue from its own child process, and destroying
        # that process (deleteLater) could then destroy the queue, which destroys the process a second time.
        process.readyReadStandardOutput.connect(self._on_process_output)
        process.finished.connect(self._on_process_finished)
        process.errorOccurred.connect(self._on_process_error)
        self._jobs_by_process[process.objectName()] = job
        self._processes[job.id] = process
        self._pending_text[job.id] = ""
        self.job_changed.emit(job)
        logger.info("Job %s: %s %s", job.id, RUN_COMMAND, job.arguments)
        process.start(RUN_COMMAND[0], [*RUN_COMMAND[1:], *job.arguments])
        self._usage_timer.start()

    def _choose_temp_folder(self, job: Job, environment: QProcessEnvironment) -> None:
        """The step keeps the system's temporary folder when it has room; when it has none (or the step already failed
        with `disk-full` there), it gets a folder of its own in the `temp` location, through TMPDIR, TEMP and TMP."""
        reason = "the step already ran out of space there" if job.must_use_app_temp else step_temp.shortage(
            step_temp.needed_bytes(job.work_root))
        if not reason:
            return
        try:
            job.temp_folder = step_temp.create_step_folder()
        except OSError as error:
            logger.error("Job %s: could not create its temporary folder (%s): %s; it uses the system's", job.id,
                         job.label, error)
            return
        logger.info("Job %s (%s) uses its own temporary folder %s: %s", job.id, job.label, job.temp_folder, reason)
        for name, value in step_temp.step_environment(job.temp_folder).items():
            environment.insert(name, value)

    def _sample_usage(self) -> None:
        """Measures, on the background pool, the own VRAM and RAM of each running step: the budget reserves the rest
        of each one's peak, and an AI step on the GPU learns its real peak. A sample that is still being taken is not
        stacked with another one."""
        running = self.running_jobs()
        if not running:
            self._usage_timer.stop()
            return
        if self._usage_task.is_running:
            return
        pids_by_job = {}
        for job in running:
            process = self._processes.get(job.id)
            if process is not None and process.processId():
                pids_by_job[job.id] = process.processId()
        if pids_by_job:
            self._usage_task.start(read_usage_by_job, self.read_step_usage, pids_by_job)

    def _apply_usage(self, usage_by_job: dict[int, tuple[int, int]]) -> None:
        """Keeps the last sample and the highest one of each step that is still running."""
        for job in self.running_jobs():
            if job.id in usage_by_job:
                vram_mb, ram_mb = usage_by_job[job.id]
                job.used_vram_mb, job.used_ram_mb = vram_mb, ram_mb
                job.peak_vram_mb, job.peak_ram_mb = max(job.peak_vram_mb, vram_mb), max(job.peak_ram_mb, ram_mb)

    def _log_memory(self, job: Job, action: str, cost: resource_budget.StepCost,
                    machine: resource_budget.Machine | None) -> None:
        """One line, in the app's log and the job's log, with the free memory the queue saw and the expected peak."""
        free = f"free {describe_machine(machine)}"
        where = "on the CPU" if job.is_forced_cpu or job.is_cpu_transcription else "on its device"
        text = (f"Job {job.id} ({job.stage}) {action} {where}: {free}; expected peak VRAM {cost.vram_mb} MB, "
                f"RAM {cost.ram_mb} MB; attempt {job.memory_failures + 1}"
                + (", memory-saving way" if self._is_reduced(job) else ""))
        logger.info(text)
        if job.log_file is not None:
            job.log_file.stamped(text)

    def _learn_peak(self, job: Job) -> None:
        """An AI step that finished well leaves in the cache the real peak it showed: the queue admits the next ones
        with the higher of the table and what was observed. The Mega is stored as a pass of the 8 base heads, converted
        from the widest pass it really ran with the measured shape (`resource_budget.mega_extra_vram_mb`)."""
        widest_pass = job.widest_mega_pass() if job.stage == resource_budget.MEGA_STAGE else 0
        is_narrow_mega = job.stage == resource_budget.MEGA_STAGE and widest_pass < resource_budget.MEGA_BASE_PASS_SIZE
        if (job.stage not in resource_budget.GPU_STEP_COSTS or job.is_cpu_transcription or job.peak_vram_mb <= 0
                or job.work_root is None or self._is_reduced(job) or is_narrow_mega):
            return
        vram_mb = job.peak_vram_mb - (resource_budget.mega_extra_vram_mb(widest_pass)
                                      if job.stage == resource_budget.MEGA_STAGE else 0)
        self._peak_tasks.submit(job.id, record_learned_peak, self.record_peak, job.stage, vram_mb, job.peak_ram_mb,
                                WorkPaths(job.work_root))

    def _sender_job(self) -> Job | None:
        """The job of the process that emitted the signal; None if that process was already released (a retried
        job gets a new process with the same name, and the old one must not speak for it)."""
        process = self.sender()
        job = self._jobs_by_process.get(process.objectName()) if process is not None else None
        return job if job is not None and self._processes.get(job.id) is process else None

    def _on_process_output(self) -> None:
        job = self._sender_job()
        if job is not None:
            self._read_output(job)

    def _on_process_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        job = self._sender_job()
        if job is not None:
            self._on_finished(job, exit_code)

    def _on_process_error(self, error: QProcess.ProcessError) -> None:
        job = self._sender_job()
        if job is not None:
            self._on_error(job, error)

    def _read_output(self, job: Job) -> None:
        process = self._processes.get(job.id)
        if process is None:
            return
        text = bytes(process.readAllStandardOutput().data()).decode("utf-8", errors="replace")
        self._consume(job, text, is_final=False)

    def _consume(self, job: Job, text: str, is_final: bool) -> None:
        """Splits complete lines (the last one may arrive cut), applies the events and leaves the rest in the log."""
        buffered = (self._pending_text.get(job.id, "") + text).replace("\r\n", "\n").replace("\r", "\n")
        lines = buffered.split("\n")
        self._pending_text[job.id] = "" if is_final else lines.pop()
        log_lines: list[str] = []
        now = self.clock()
        has_events = False
        milestones_before = len(job.milestones)
        if any(line.strip() for line in lines):
            job.last_news_at = now
        for line in lines:
            try:
                event = parse_line(line)
            except ProtocolError as error:
                logger.warning("Job %s: invalid progress line (%s): %s", job.id, error, line[:120])
                event = None
            if event is None:
                log_lines.append(line)
                continue
            apply_event(job, event, now)
            if job.log_file is not None:
                job.log_file.event(event)
            has_events = True
        group = self.group_of(job)
        if has_events and group is not None:
            group.throughput.add(now, group.overall_fraction())
        log_text = "".join(line + "\n" for line in log_lines)
        if log_text.strip():
            if job.log_file is not None:
                job.log_file.write(log_text)
            job.log = (job.log + log_text)[-LOG_LIMIT_CHARACTERS:]
            self.log_appended.emit(job, log_text)
        if has_events or log_text.strip():
            self.job_changed.emit(job)
        for milestone in job.milestones[milestones_before:]:
            self.job_milestone.emit(job, milestone)
        if len(job.milestones) > milestones_before:
            self._schedule()

    def _on_error(self, job: Job, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart and job.id in self._processes:
            job.error = ErrorInfo("start-failed", {"script": RUN_COMMAND[0]})
            job.log += f"\n{job.error}\n"
            logger.error("Could not start job %s (%s)", job.id, RUN_COMMAND)
            self._finish(job, JobStatus.FAILED, exit_code=None)

    def _on_finished(self, job: Job, exit_code: int) -> None:
        if job.id not in self._processes:
            return
        self._read_output(job)
        self._consume(job, "", is_final=True)
        if job.is_cancel_requested:
            self._finish(job, JobStatus.CANCELLED, exit_code)
        elif exit_code == 0:
            self._learn_peak(job)
            self._finish(job, JobStatus.DONE, exit_code)
        else:
            job.error = failure_of(job)
            traceback_text = last_traceback(job.log)
            logger.error("Job %s (%s) ended with code %s: %s%s", job.id, job.label, exit_code, job.error,
                         f"\n{traceback_text}" if traceback_text else "")
            if exit_code == EXIT_OUT_OF_MEMORY and not job.error.is_out_of_memory:
                job.error = ErrorInfo(self._memory_code_of(job), detail=job.error.detail)
            if job.error.is_out_of_memory and self._retry_out_of_memory(job):
                return
            if job.error.code == DISK_FULL and self._retry_on_app_temp(job):
                return
            self._finish(job, JobStatus.FAILED, exit_code)

    def _memory_code_of(self, job: Job) -> str:
        """The code of an exit for lack of memory that reported none: the GPU's for an AI step on the GPU, else RAM."""
        return GPU_OUT_OF_MEMORY if self._is_on_gpu(job) else RAM_OUT_OF_MEMORY

    def _is_on_gpu(self, job: Job) -> bool:
        return self._is_gpu_job(job) and not job.is_cpu_transcription

    def _retry_out_of_memory(self, job: Job) -> bool:
        """A step that ran out of memory is not failed: it goes back to the queue, which waits until the machine has
        its peak free and runs it again, each time a lighter way. 1st time: the same way (alone, if it shared the GPU
        with another AI step: the competition was the cause). 2nd: its memory-saving way, if it has one (the Mega
        with half the heads; the others in half precision or small batches). Then an AI step that ran out of GPU
        memory moves to the CPU; one that ran out of RAM does not (the CPU way needs more RAM). Only when none is left
        is it failed (False)."""
        job.memory_failures += 1
        if job.memory_failures == 1:
            if self._is_on_gpu(job) and job.has_gpu_neighbors:
                job.is_exclusive, job.mega_pass_size = True, resource_budget.MEGA_BASE_PASS_SIZE
            way = "the same way" + (" alone" if job.is_exclusive else "")
        elif not job.has_retried_smaller and self._can_retry_smaller(job):
            job.has_retried_smaller, job.is_reduced = True, True
            if job.stage == resource_budget.MEGA_STAGE:
                job.mega_pass_limit = max(resource_budget.MEGA_MIN_PASS_SIZE, job.widest_mega_pass() // 2)
            way = "at a smaller size"
        elif self._is_on_gpu(job) and job.error.is_gpu_memory:
            job.is_forced_cpu, job.is_exclusive, job.is_reduced, job.mega_pass_limit = True, False, False, None
            way = "on the CPU"
        else:
            logger.error("Job %s (%s) ran out of memory %s times and has no lighter way left: %s", job.id, job.label,
                         job.memory_failures, job.error)
            return False
        cost, _ = self._cost_of(job, PassReading(job.start_machine))
        logger.warning("Job %s (%s) ran out of memory (%s); free memory when it started: %s; it waits for %s MB of "
                       "VRAM and %s MB of RAM and runs again %s", job.id, job.label, job.error,
                       describe_machine(job.start_machine), cost.vram_mb, cost.ram_mb, way)
        if job.log_file is not None:
            job.log_file.stamped(f"Out of memory ({job.error}); it waits for memory and runs again {way}")
        self._requeue_waiting_for_memory(job)
        return True

    def _retry_on_app_temp(self, job: Job) -> bool:
        """A step that ran out of space in the system's temporary folder runs once more in the app's own; False when
        it already ran there or was retried."""
        if job.temp_folder is not None or job.has_retried_on_app_temp:
            return False
        job.has_retried_on_app_temp = job.must_use_app_temp = True
        logger.warning("Job %s (%s) ran out of space in the system's temporary folder (%s); it runs again in its own",
                       job.id, job.label, job.error)
        if job.log_file is not None:
            job.log_file.stamped(f"Out of disk space ({job.error}); it runs again with its own temporary folder")
        self._requeue(job)
        return True

    def _can_retry_smaller(self, job: Job) -> bool:
        """Whether the step has a lighter way on the GPU it did not run yet: the Mega with fewer heads per pass, the
        others their memory-saving way (half precision, small batches) if they have one."""
        if not self._is_on_gpu(job):
            return False
        if job.stage == resource_budget.MEGA_STAGE:
            return job.mega_pass_size > resource_budget.MEGA_MIN_PASS_SIZE
        return resource_budget.reduced_vram_mb(job.stage) is not None and not self._is_reduced(job)

    def _requeue_waiting_for_memory(self, job: Job) -> None:
        """Puts the job back in the queue with no failure shown; it starts when its peak fits in the free memory."""
        job.is_waiting_for_memory, job.memory_wait_since, job.has_logged_memory_wait = True, self.clock(), False
        self._requeue(job)

    def _requeue(self, job: Job) -> None:
        """Puts a job that ran back in the queue to run again, with no failure shown."""
        self._release_process(job)
        job.log += f"{job.error}\n"
        job.status, job.error, job.exit_code = JobStatus.QUEUED, NO_ERROR, None
        job.steps, job.started_at, job.throughput = [], None, ThroughputWindow()
        self.job_changed.emit(job)
        self._schedule()

    def _release_process(self, job: Job) -> None:
        process = self._processes.pop(job.id, None)
        self._pending_text.pop(job.id, None)
        if self._is_on_gpu(job):
            self._has_gpu_memory_returned = True
        if job.mega_allowance_file is not None:
            job.mega_allowance_file.unlink(missing_ok=True)
            job.mega_allowance_file.with_suffix(".tmp").unlink(missing_ok=True)
            job.mega_allowance_file = None
        if job.temp_folder is not None:
            step_temp.remove_step_folder(job.temp_folder)
            job.temp_folder = None
        if process is not None:
            self._jobs_by_process.pop(process.objectName(), None)
            process.deleteLater()

    def _finish(self, job: Job, status: JobStatus, exit_code: int | None) -> None:
        now = self.clock()
        job.status, job.exit_code = status, exit_code
        job.finished_at, job.finished_wall = now, datetime.now()
        settle_steps(job, now)
        if job.log_file is not None:
            job.log_file.finished(status.value, exit_code, job.error)
        if status == JobStatus.DONE:
            record_job_devices(job)
        self._release_process(job)
        self.job_changed.emit(job)
        self.job_finished.emit(job)
        if status in (JobStatus.FAILED, JobStatus.CANCELLED):
            self._cancel_dependents(job)
        self._schedule()

    def _cancel_dependents(self, stopped: Job) -> None:
        """In a group, what needed a step that failed or was cancelled does not run (it would read missing inputs,
        or the old outputs of an earlier run): it is cancelled with the reason. What only needed the audio goes on if
        the fetch had already announced that it was ready."""
        group = self.group_of(stopped)
        if group is None:
            return
        dependents = dependent_stages(stopped.stage)
        for job in group.jobs:
            if job.status != JobStatus.QUEUED or job.stage not in dependents:
                continue
            stage = STAGES_BY_ID.get(job.stage)
            if stage is not None and stage.needs_only_audio and AUDIO_MILESTONE in stopped.milestones:
                continue
            job.error = ErrorInfo("step-not-run")
            self.cancel(job)


def record_job_devices(job: Job) -> None:
    """Keeps in the step's record (zapada.works.step_versions) the processors its engines reported, so that the Work
    panel says where each step ran after the jobs panel is cleared or the app restarts."""
    if job.work_root is None or job.started_at is None or job.finished_at is None or job.finished_wall is None:
        return
    devices = {step.device for step in job.steps if step.device}
    started_wall = job.finished_wall - timedelta(seconds=job.finished_at - job.started_at)
    step_versions.record_step_devices(job.work_root, job.stage, devices, started_wall)


def describe_machine(machine: resource_budget.Machine | None) -> str:
    if machine is None or machine is UNREAD_MACHINE:
        return "not read"
    vram = "unknown" if machine.free_vram_mb is None else f"{machine.free_vram_mb} MB"
    return f"VRAM {vram}, RAM {machine.free_ram_mb} MB"


def read_audio_seconds(paths: WorkPaths) -> float:
    """Length of the work's audio in seconds; 0 if it cannot be read (the peak is stored anyway, without a length)."""
    try:
        return float(soundfile.info(str(paths.audio_file)).duration)
    except (OSError, RuntimeError) as error:
        logger.warning("Could not read the length of %s: %s", paths.audio_file, error)
        return 0.0


TRACEBACK_HEADER = "Traceback (most recent call last):"


def failure_of(job: Job) -> ErrorInfo:
    """Why a job failed: the error of the step that reported it, else the one the process reported outside any step,
    else (a process that died without reporting) an unexpected error with the most useful line of its log."""
    failed = job.failed_step
    if failed is not None and failed.error:
        return failed.error
    if job.process_error:
        return job.process_error
    return ErrorInfo(UNEXPECTED_ERROR, detail=last_log_line(job.log))


def last_traceback(log: str) -> str:
    """The last Python traceback of the log, from its header to the end, or "" if there is none."""
    start = log.rfind(TRACEBACK_HEADER)
    return log[start:].rstrip() if start >= 0 else ""


def last_log_line(log: str) -> str:
    """The most useful line of the log: the exception line of its last traceback (the first unindented line after
    the frames), else the last line with a letter or a digit. Never a caret line ("^") that marks a column."""
    traceback_lines = last_traceback(log).splitlines()[1:]
    exception_line = next((line.strip() for line in traceback_lines if line.strip() and not line[0].isspace()), "")
    if exception_line:
        return exception_line
    return next((line.strip() for line in reversed(log.splitlines()) if any(char.isalnum() for char in line)), "")
