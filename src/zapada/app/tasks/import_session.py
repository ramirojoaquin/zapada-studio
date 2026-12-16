"""An import from start to end: downloading or reading the video (fetch) and the pipeline that runs right after it.

It is a TaskSession (task_session.py) with the fetch and the steps that are queued when it reports the audio is ready
or ends. While the steps are not queued they show as pending in the dialog.

A recording is separated first (pipeline.import_steps). When the curation of the separation (curate-stems) ends, what
follows depends on which tracks stayed (pipeline.steps_after_separation): the vocals and their lyrics only with vocals,
DrumSep only with a drum kit, the spectrograms of the separated tracks and the notes of every track or, when a single
instrument plays, of that one from the original mix (zapada.works.parts.solo_part), both computed again as each
separation ends (TaskSession.refresh_follow_ups), "other" last, only if it stayed, then the chords and the sections.
The queue gives every separation the GPU before the lyrics and the notes (separation first, jobs.py). The score is made
on demand. From the start the list shows those steps as pending (`expected_stages`); the curation replaces the
announcement with the real ones.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject

from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_session import TaskSession
from zapada.app.ui.live_text import translate
from zapada.errors import NO_ERROR, CodedError, ErrorInfo
from zapada.separation.curated_tracks import record_curation_decision
from zapada.separation.stem_curation import read_stem_curation, stem_key
from zapada.works import pipeline
from zapada.works.media import MediaKind
from zapada.works.stages import CURATE_STEMS_STAGE, FETCH_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# Steps whose result decides what is queued next: the curation of the separation says which tracks stayed.
FOLLOW_UP_STAGES = (CURATE_STEMS_STAGE,)



def read_drums_style(paths: WorkPaths) -> str:
    """The style of the drums the curation heard; empty without a verdict or if curation.json cannot be read (the row
    then says it without the style)."""
    try:
        curation = read_stem_curation(paths.curation_file)
    except CodedError as error:
        logger.warning("Could not read the drums style of %s: %s", paths.root, error)
        return ""
    return curation.drums_style if curation is not None and curation.drums is not None else ""

@dataclass(frozen=True)
class NewWorkRequest:
    source: str
    name: str
    is_quick: bool
    kind: MediaKind = MediaKind.VIDEO
    is_video_wanted: bool = True
    is_lyrics_wanted: bool = True
    # Whether "other" is split during the import; None follows the setting (AppSettings.is_others_separation_at_import).
    is_others_separation_wanted: bool | None = None


class ImportSession(TaskSession):
    def __init__(self, queue: JobQueue, runner: PipelineRunner, request: NewWorkRequest, title: str, root: Path,
                 fetch_job: Job, parent: QObject | None = None) -> None:
        super().__init__(queue, runner, lambda: translate("TaskProgress", "Importing work"), title, root,
                         [fetch_job], parent)
        self.request = request
        self.fetch_job = fetch_job
        self.pending_stages = pipeline.import_steps(request.kind)
        self.awaiting_stages: set[str] = set()
        self.is_promotion_pending = False
        self.final_label = lambda: translate("TaskProgress", "Open work")
        self.expected_stages = self._announce_missing(pipeline.separation_steps(request.is_lyrics_wanted,
                                                                                request.is_others_separation_wanted
                                                                                is not False)
                                                      if request.kind not in (MediaKind.MIDI, MediaKind.SCORE)
                                                      else [])
        self._highest_fraction = 0.0

    def update_work(self, root: Path, title: str) -> None:
        """An import without a name becomes a project when the fetch ends: the folder and the title change."""
        self.root, self.title = root, title
        self.changed.emit()

    def start_early_pipeline(self) -> None:
        """The fetch reported the audio is ready: the steps that only need audio.wav are queued now (the separation
        included), while the video keeps downloading. The rest is queued when the fetch ends (`start_pipeline`)."""
        self._enqueue_stages([stage for stage in self.pending_stages
                              if pipeline.STAGES_BY_ID[stage].needs_only_audio])

    def start_pipeline(self, root: Path | None = None) -> None:
        """Queues what is missing of the pipeline as a group, like "Complete missing steps"."""
        if root is not None:
            self.root = root
        self._enqueue_stages(list(self.pending_stages))

    def continue_after(self, job: Job) -> None:
        """A job of this import ended: if it was the curation of the separation, queues what follows from the tracks
        that stayed."""
        if job.stage not in self.awaiting_stages or job.is_active:
            return
        self.awaiting_stages.discard(job.stage)
        if job.status != JobStatus.DONE:
            return
        self.expected_stages = []
        self._plan_after_separation()

    def answer_held(self, stage: str, choice: str) -> None:
        """The person answered "drum kit or percussion?" in the dialog: the answer is saved like the Tracks panel does
        and what it allows (DrumSep, for a drum kit) is queued."""
        try:
            record_curation_decision(WorkPaths(self.root).curation_file, stem_key(pipeline.SPLIT_STAGES[stage]),
                                     "answer", choice)
        except (OSError, ValueError, CodedError) as error:
            logger.error("Could not save the answer %s for %s in %s: %s", choice, stage, self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()
            return
        self.error = NO_ERROR
        self._plan_after_separation()

    def _plan_after_separation(self) -> None:
        """Queues what the curation leaves to do and keeps in the list the steps it leaves out on purpose."""
        paths = WorkPaths(self.root)
        follow_up = [stage for stage in pipeline.steps_after_separation(paths, self.request.is_lyrics_wanted)
                     if not self._has_stage(stage)]
        self.held_stages = pipeline.held_after_separation(paths)
        self.drums_style = read_drums_style(paths)
        self.pending_stages.extend(follow_up)
        self.changed.emit()
        self._enqueue_stages(follow_up)

    def _has_stage(self, stage: str) -> bool:
        return stage in self.pending_stages or any(job.stage == stage for job in self.jobs)

    def cancel(self) -> None:
        """Cancels the whole import: the active jobs and what was left to queue."""
        for job in [job for job in self.jobs if job.is_active]:
            self.queue.cancel(job)
        self.pending_stages = []
        self.expected_stages = []
        self.held_stages = {}
        self.awaiting_stages.clear()
        self.changed.emit()

    def _announce_missing(self, stages: list[str]) -> list[str]:
        """The announced steps that are not queued or pending yet."""
        return [stage for stage in stages if not self._has_stage(stage)]

    def overall_fraction(self) -> float:
        """The global bar does not go back: when the curation ends the announced steps are replaced by the real ones
        and the total changes."""
        self._highest_fraction = max(self._highest_fraction, super().overall_fraction())
        return self._highest_fraction

    @property
    def has_follow_up(self) -> bool:
        return bool(self.awaiting_stages)

    def _enqueue_stages(self, stages: list[str]) -> None:
        if not stages or self.is_blocked:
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
        """A retry of the curation of the separation waits for its result again to queue what follows."""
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
