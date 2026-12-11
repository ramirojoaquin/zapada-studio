"""An import from start to end: downloading or reading the video (fetch) and the pipeline that runs right after it.

It is a TaskSession (task_session.py) with the fetch and the steps that are queued when it reports the audio is ready
or ends. While the steps are not queued they show as pending in the dialog.

When the mode detection (IMP-04) ends the import waits: if the detection is confident it goes on by itself after
AUTO_CONTINUE_SECONDS with the detected mode, unless the user asks to go on now or to change the mode (the countdown
stops and waits for the choice); if it is doubtful it asks and, meanwhile, queues what serves the possible modes
(pipeline.shared_steps). From the start the list shows the steps that come next (`expected_stages`).

Every mode separates. When the curation of the separation (curate-stems) ends, what follows depends on which tracks
stayed (pipeline.steps_after_separation); if the mode is still undecided then, it waits for the decision.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_session import TaskSession
from zapada.app.ui.live_text import translate
from zapada.errors import NO_ERROR, CodedError, ErrorInfo
from zapada.works import pipeline
from zapada.works.media import MediaKind
from zapada.works.modes import CHOSEN_BY_USER, MODE_DETECT, ModeChoice, candidate_modes, read_mode
from zapada.works.stages import CURATE_STEMS_STAGE, DETECT_MODE_STAGE, FETCH_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# Steps whose result decides what is queued next (the detection chooses the mode, the curation of the separation says
# which tracks stayed).
FOLLOW_UP_STAGES = (DETECT_MODE_STAGE, CURATE_STEMS_STAGE)
# With a confident detection the import goes on by itself after this time, if nobody asked for something else (IMP-04).
AUTO_CONTINUE_SECONDS = 10.0
# How often the clock is checked during the countdown: finer than a second so the number does not jump by two.
COUNTDOWN_TICK_MILLISECONDS = 200


class ModeQuestion(Enum):
    """What the import waits for after the detection: nothing, the end of the countdown (confident), the answer to the
    question (doubtful) or the choice of the user who asked to change the mode during the countdown."""

    NONE = "none"
    COUNTDOWN = "countdown"
    DOUBTFUL = "doubtful"
    CHOOSING = "choosing"


@dataclass(frozen=True)
class NewWorkRequest:
    source: str
    name: str
    is_quick: bool
    kind: MediaKind = MediaKind.VIDEO
    mode: str = MODE_DETECT
    is_video_wanted: bool = True
    is_lyrics_wanted: bool = True


class ImportSession(TaskSession):
    """`mode_question_raised` is emitted when the detection ends and the user has to decide (doubtful): the dialog shows
    even if it was closed. The countdown uses the queue clock (`queue.clock`), so the tests do not wait 10 real
    seconds."""

    mode_question_raised = Signal()

    def __init__(self, queue: JobQueue, runner: PipelineRunner, request: NewWorkRequest, title: str, root: Path,
                 fetch_job: Job, parent: QObject | None = None) -> None:
        super().__init__(queue, runner, lambda: translate("TaskProgress", "Importing work"), title, root,
                         [fetch_job], parent)
        self.request = request
        self.fetch_job = fetch_job
        self.pending_stages = pipeline.import_steps(request.kind, request.mode)
        self.awaiting_stages: set[str] = set()
        self.is_separation_follow_up_deferred = False
        self.is_promotion_pending = False
        self.final_label = lambda: translate("TaskProgress", "Open work")
        self.expected_stages = self._announce_missing(pipeline.announced_steps(request.mode, request.is_lyrics_wanted)
                                                      if request.kind not in (MediaKind.MIDI, MediaKind.SCORE)
                                                      else [])
        self.detected_mode: ModeChoice | None = None
        self.mode_question = ModeQuestion.NONE
        self.continue_deadline = 0.0
        self._shown_seconds = 0
        self._highest_fraction = 0.0
        self._countdown = QTimer(self)
        self._countdown.setInterval(COUNTDOWN_TICK_MILLISECONDS)
        self._countdown.timeout.connect(self.tick_countdown)

    def update_work(self, root: Path, title: str) -> None:
        """An import without a name becomes a project when the fetch ends: the folder and the title change."""
        self.root, self.title = root, title
        self.changed.emit()

    def start_early_pipeline(self) -> None:
        """The fetch reported the audio is ready: the steps that only need audio.wav are queued now, while the video
        keeps downloading (the mode detection and the separation included). The rest is queued when the fetch ends
        (`start_pipeline`). A mode chosen by hand is recorded now: it keeps it as pending until obra.json exists."""
        self._record_requested_mode()
        self._enqueue_stages([stage for stage in self.pending_stages
                              if pipeline.STAGES_BY_ID[stage].needs_only_audio])

    def start_pipeline(self, root: Path | None = None) -> None:
        """Queues what is missing of the pipeline as a group, like "Run what is missing"."""
        if root is not None:
            self.root = root
        self._record_requested_mode()
        self._enqueue_stages(list(self.pending_stages))

    def _record_requested_mode(self) -> None:
        """A mode chosen by hand is written to obra.json before queuing; with "detect" the detection writes it."""
        if self.request.mode == MODE_DETECT or self.request.kind in (MediaKind.MIDI, MediaKind.SCORE):
            return
        try:
            pipeline.record_mode(WorkPaths(self.root), ModeChoice(self.request.mode, CHOSEN_BY_USER))
        except (OSError, CodedError) as error:
            logger.error("Could not save the mode of %s: %s", self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()

    def continue_after(self, job: Job) -> None:
        """A job of this import ended: if it was the detection or the curation of the separation, queues what follows
        from the result (detected mode, tracks that stayed). If the mode is still undecided, what follows the
        separation waits for it (piano solo and orchestra do not transcribe the separated tracks)."""
        if job.stage not in self.awaiting_stages or job.is_active:
            return
        self.awaiting_stages.discard(job.stage)
        if job.status != JobStatus.DONE:
            return
        paths = WorkPaths(self.root)
        if job.stage == DETECT_MODE_STAGE:
            self._wait_for_mode(paths)
            return
        if self.is_awaiting_mode:
            self.is_separation_follow_up_deferred = True
            return
        self._follow_separation(paths)

    def _follow_separation(self, paths: WorkPaths) -> None:
        self.is_separation_follow_up_deferred = False
        self.expected_stages = []
        self._enqueue_follow_up(pipeline.steps_after_separation(paths, self.request.is_lyrics_wanted))

    def _enqueue_follow_up(self, follow_up: list[str]) -> None:
        self.pending_stages.extend(stage for stage in follow_up if stage not in self.pending_stages)
        self._enqueue_stages(follow_up)

    def _wait_for_mode(self, paths: WorkPaths) -> None:
        """The detection ended: waits for the user's decision; with a doubtful result queues now what serves the
        possible modes. Without a saved mode (the detection writes it before ending, so it should not happen) the
        pipeline of a work without a mode goes on."""
        choice = read_mode(pipeline.read_stored_mode_document(paths))
        if choice is None:
            logger.error("The detection of %s ended without leaving the mode in obra.json", self.root)
            self._enqueue_follow_up(pipeline.steps_after_detection(""))
            return
        self.detected_mode = choice
        if choice.doubtful:
            self.mode_question = ModeQuestion.DOUBTFUL
            self._enqueue_stages([stage for stage in pipeline.shared_steps(candidate_modes(choice))
                                  if not self._has_stage(stage)])
            self.changed.emit()
            self.mode_question_raised.emit()
            return
        self.mode_question = ModeQuestion.COUNTDOWN
        self.continue_deadline = self.queue.clock() + AUTO_CONTINUE_SECONDS
        self._shown_seconds = self.seconds_until_continue
        self._countdown.start()
        self.changed.emit()

    def _has_stage(self, stage: str) -> bool:
        return stage in self.pending_stages or any(job.stage == stage for job in self.jobs)

    @property
    def seconds_until_continue(self) -> int:
        """Whole seconds left before going on by itself (rounded up: the countdown shows 10, 9... 1)."""
        return max(0, math.ceil(self.continue_deadline - self.queue.clock()))

    def tick_countdown(self) -> None:
        """One tick of the countdown before continuing with the detected mode (its timer calls it every second)."""
        if self.mode_question != ModeQuestion.COUNTDOWN or self.detected_mode is None:
            self._countdown.stop()
            return
        seconds = self.seconds_until_continue
        if seconds == 0:
            self._continue_with_mode(self.detected_mode.value)
        elif seconds != self._shown_seconds:
            self._shown_seconds = seconds
            self.changed.emit()

    def cancel(self) -> None:
        """Cancels the whole import: the active jobs, what was left to queue and the wait for the mode."""
        for job in [job for job in self.jobs if job.is_active]:
            self.queue.cancel(job)
        self._countdown.stop()
        self.mode_question = ModeQuestion.NONE
        self.pending_stages = []
        self.expected_stages = []
        self.awaiting_stages.clear()
        self.changed.emit()

    def request_mode_change(self) -> None:
        """"Change the mode" during the countdown: the countdown stops and the import waits for the choice."""
        if self.mode_question != ModeQuestion.COUNTDOWN:
            return
        self._countdown.stop()
        self.mode_question = ModeQuestion.CHOOSING
        self.changed.emit()

    def accept_detected_mode(self) -> None:
        """"Continue now" (during the countdown) or "Continue with the detected mode": if it was confident it goes on
        with the detection's choice; if it was doubtful, the provisional mode becomes a user choice."""
        if self.detected_mode is None or not self.is_awaiting_mode:
            return
        if self.detected_mode.doubtful or self.mode_question == ModeQuestion.CHOOSING:
            self.choose_mode(self.detected_mode.value)
        else:
            self._continue_with_mode(self.detected_mode.value)

    def choose_mode(self, mode: str) -> None:
        """The user chose the mode (a change of the detected mode or the answer to the doubt): it is saved as theirs and
        the import goes on with that mode. If it cannot be saved, it keeps waiting and shows the error."""
        if not self.is_awaiting_mode:
            return
        try:
            pipeline.record_mode(WorkPaths(self.root), ModeChoice(mode, CHOSEN_BY_USER))
        except (OSError, CodedError) as error:
            logger.error("Could not save the chosen mode of %s: %s", self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()
            return
        self._continue_with_mode(mode)

    def _continue_with_mode(self, mode: str) -> None:
        self._countdown.stop()
        self.mode_question = ModeQuestion.NONE
        self.error = NO_ERROR
        self.expected_stages = self._announce_missing(pipeline.announced_steps(mode, self.request.is_lyrics_wanted))
        follow_up = [stage for stage in pipeline.steps_after_detection(mode) if not self._has_stage(stage)]
        self._enqueue_follow_up(follow_up)
        if self.is_separation_follow_up_deferred:
            self._follow_separation(WorkPaths(self.root))
        self.changed.emit()

    def _announce_missing(self, stages: list[str]) -> list[str]:
        """The announced steps that are not queued or pending yet."""
        return [stage for stage in stages if not self._has_stage(stage)]

    @property
    def is_awaiting_mode(self) -> bool:
        return self.mode_question != ModeQuestion.NONE

    @property
    def needs_user_decision(self) -> bool:
        """The user has to decide the mode (doubtful) or already asked to change it: the countdown does not go on by
        itself."""
        return self.mode_question in (ModeQuestion.DOUBTFUL, ModeQuestion.CHOOSING)

    def overall_fraction(self) -> float:
        """The global bar does not go back: when the mode is decided the announced steps are replaced by the real ones
        and the total changes."""
        self._highest_fraction = max(self._highest_fraction, super().overall_fraction())
        return self._highest_fraction

    @property
    def has_follow_up(self) -> bool:
        return bool(self.awaiting_stages) or self.is_awaiting_mode

    @property
    def is_active(self) -> bool:
        """While it waits for the mode decision, the import is still running even if no job runs."""
        return super().is_active or self.is_awaiting_mode

    def _enqueue_stages(self, stages: list[str]) -> None:
        if not stages:
            return
        try:
            group = self.runner.run_full_pipeline(self.root, stages, self.title)
        except (OSError, ValueError, CodedError) as error:
            logger.error("Could not queue the pipeline of %s: %s", self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()
            return
        self.error = NO_ERROR
        self.jobs.extend(group.jobs)
        self.awaiting_stages.update(stage for stage in stages if stage in FOLLOW_UP_STAGES)
        self.pending_stages = [stage for stage in self.pending_stages if stage not in stages]
        self.expected_stages = [stage for stage in self.expected_stages if stage not in stages]
        self.changed.emit()

    def _replace(self, stale: list[Job], fresh: list[Job]) -> None:
        """A retry of the detection or the separation waits for its result again to queue what follows."""
        super()._replace(stale, fresh)
        self.awaiting_stages.update(job.stage for job in fresh if job.stage in FOLLOW_UP_STAGES)

    def retry(self, job: Job | None) -> None:
        """Retries the fetch, or the failed pipeline step together with what depended on it and did not run."""
        if job is None:
            if self.pending_stages:
                self.start_pipeline(self.root)
            return
        if job.stage == FETCH_STAGE:
            fresh = self.queue.enqueue(job.label, job.arguments, job.work_root, FETCH_STAGE,
                                       work_title=job.work_title)
            self.fetch_job = fresh
            self._replace([job], [fresh])
            return
        super().retry(job)

    @property
    def is_fetch_done(self) -> bool:
        return self.fetch_job.status == JobStatus.DONE

    @property
    def is_blocked(self) -> bool:
        """The fetch failed or was cancelled: the pipeline will not be queued."""
        return self.fetch_job.status in (JobStatus.FAILED, JobStatus.CANCELLED)

    @property
    def can_finish(self) -> bool:
        """While the work waits to become a project (its folder is still going to move) it cannot be opened."""
        return self.is_fetch_done and not self.is_promotion_pending
