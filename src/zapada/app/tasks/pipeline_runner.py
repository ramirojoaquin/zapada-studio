"""Queues pipeline steps of a work: a single one (run or redo), what is missing or the steps of the work.

The jobs panel, the Work panel of the work and the dialog that follows an import use it, so the arguments, the backup
copies and the "falling notes video" option come from a single place.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import Job, JobGroup, JobQueue, JobRequest, JobStatus
from zapada.app.tasks.step_labels import (
    IMPORT_WORK_LABEL,
    REMAINING_STEPS_LABEL,
    REPROCESS_LABEL,
    SEPARATE_STEMS_LABEL,
    stage_label,
    task_heading,
    work_stage_label,
)
from zapada.app.tasks.task_session import PlannedContinuation, TaskRequest
from zapada.app.ui.live_text import translate
from zapada.errors import CodedError
from zapada.lyrics.document import REPLACE_EDITED_ARGUMENT
from zapada.works import pipeline
from zapada.works.media import MediaKind, work_kind
from zapada.works.pipeline import RemainingPlan, StageState, StageStatus
from zapada.works.stages import CURATE_STEMS_STAGE, IMPORT_SCORE_STAGE, LYRICS_STAGE, STRUCTURE_STAGE
from zapada.works.step_versions import plan_reprocess, reprocess_first_steps
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)



def make_backup_hook(paths: WorkPaths, stage: str):
    """Before starting, copies to backups/ what the step is going to replace (if there is anything); an OSError fails
    the job without running it."""
    def back_up(job: Job) -> None:
        target = pipeline.backup_outputs(paths, stage)
        if target is not None:
            job.log += translate("PipelineRunner", "Previous results copied to {path}").format(path=target) + "\n"
            logger.info("Job %s: backup copy in %s", job.id, target)

    return back_up


def score_draft_labels() -> pipeline.ScoreDraftLabels:
    """The texts of a score draft in the app's language."""
    return pipeline.ScoreDraftLabels(translate("ScoreDraft", "Automatic draft"),
                                     translate("ScoreDraft", "{part}, right hand"),
                                     translate("ScoreDraft", "{part}, left hand"))


class PipelineRunner(QObject):
    def __init__(self, queue: JobQueue, settings: AppSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.settings = settings

    def work_kind(self, root: Path) -> MediaKind:
        return work_kind(pipeline.read_work_document(WorkPaths(root)))

    @staticmethod
    def _is_redo(paths: WorkPaths, stage: str, kind: MediaKind) -> bool:
        """Running the stage again: it already ran (its output is done or outdated)."""
        return pipeline.derive_stage_state(paths, stage, kind).status in (StageStatus.DONE, StageStatus.OUTDATED)

    def states(self, root: Path) -> dict[str, StageState]:
        return pipeline.derive_stage_states(WorkPaths(root), self.work_kind(root))

    def remaining_plan(self, root: Path) -> RemainingPlan:
        return pipeline.plan_remaining(self.states(root), self.queue.active_stages(root))

    def request(self, root: Path, stage: str, document: dict | None = None, score_file: Path | None = None,
                extra_arguments: tuple[str, ...] = ()) -> JobRequest:
        paths = WorkPaths(root)
        document = pipeline.read_work_document(paths) if document is None else document
        if stage == IMPORT_SCORE_STAGE:
            if score_file is None:
                raise CodedError("score-file-required")
            arguments = [IMPORT_SCORE_STAGE, str(score_file), str(paths.transcription_dir)]
        else:
            is_redo = self._is_redo(paths, stage, work_kind(document))
            arguments = pipeline.stage_arguments(stage, paths, document, is_redo,
                                                 score_draft_labels()) + list(extra_arguments)
            if stage == LYRICS_STAGE and "--realign-verse" not in arguments:
                arguments.append(REPLACE_EDITED_ARGUMENT)
            if stage == STRUCTURE_STAGE:
                arguments.append(REPLACE_EDITED_ARGUMENT)
        return JobRequest(work_stage_label(paths, stage), arguments, stage, make_backup_hook(paths, stage),
                          str(document.get("title") or root.name))

    def run_stage(self, root: Path, stage: str, score_file: Path | None = None,
                  extra_arguments: tuple[str, ...] = (), is_forced_cpu: bool = False) -> Job:
        request = self.request(root, stage, score_file=score_file, extra_arguments=extra_arguments)
        return self.queue.enqueue(request.label, request.arguments, root, request.stage, request.before_start,
                                  request.work_title, is_forced_cpu)

    def stage_task(self, root: Path, stage: str, title: str, score_file: Path | None = None,
                   extra_arguments: tuple[str, ...] = (), is_forced_cpu: bool = False) -> TaskRequest:
        """The action of running or redoing a step, ready for the progress dialog. A separation run by hand is followed
        by the steps that read its tracks (`pipeline.follow_up_stages`: their spectrograms and notes, and for "other"
        the chords and the sections), in the same dialog."""
        is_redo = self._is_redo(WorkPaths(root), stage, self.work_kind(root))
        return TaskRequest(root, title, lambda: task_heading(stage, is_redo),
                           lambda: [self.run_stage(root, stage, score_file=score_file,
                                                   extra_arguments=extra_arguments, is_forced_cpu=is_forced_cpu)],
                           stages=() if "--realign-verse" in extra_arguments else (stage,),
                           follow_up_stages=(pipeline.follow_up_stages(stage)
                                             if stage in pipeline.PART_SEPARATION_STAGES else ()))

    def tempo_task(self, root: Path, title: str, bpm: float, on_finish=None) -> TaskRequest:
        """Changing the tempo of a score work: rewrites the MIDI and the notes and renders the audio again. For the
        queue the job counts as a score import (it uses the same files)."""
        label = stage_label(IMPORT_SCORE_STAGE)
        return TaskRequest(
            root, title, lambda: translate("TaskProgress", "Changing the tempo to {bpm} beats per minute").format(
                bpm=f"{bpm:g}"),
            lambda: [self.queue.enqueue(label, ["set-tempo", str(root), f"{bpm:g}"], root, IMPORT_SCORE_STAGE, None,
                                        title)],
            final_label=lambda: translate("TaskProgress", "Reload the work"), on_finish=on_finish,
            finishes_itself=True)

    def remaining_task(self, root: Path, title: str) -> TaskRequest:
        """The action of completing what is missing of the work, ready for the progress dialog."""
        def enqueue() -> list[Job]:
            group = self.run_remaining(root)
            return group.jobs if group is not None else []

        return TaskRequest(root, title, lambda: translate("PipelineRunner", REMAINING_STEPS_LABEL), enqueue,
                           stages=tuple(self.remaining_plan(root).steps))

    def separate_task(self, root: Path, title: str) -> TaskRequest:
        """The "Separate instruments" action of a work without separated tracks: the separation, the spectrograms
        of its tracks and the transcription of its tracks (or of its solo instrument, from the mix) are queued."""
        def steps() -> list[str]:
            document = pipeline.read_work_document(WorkPaths(root))
            return pipeline.separation_steps(pipeline.is_lyrics_wanted(document),
                                             pipeline.is_others_separation_wanted(document))

        def enqueue() -> list[Job]:
            return self.run_full_pipeline(root, steps(), title, SEPARATE_STEMS_LABEL).jobs

        return TaskRequest(root, title, lambda: translate("TaskProgress", "Separating instruments"), enqueue,
                           stages=tuple(steps()))

    def reprocess_task(self, root: Path, title: str, stages: list[str], declined: list[str] = (),
                       forced: list[str] = ()) -> TaskRequest:
        """Brings the work up to date in one action (step_versions.plan_reprocess): `stages` are the steps the person
        kept, `declined` the outdated or missing ones they unchecked and `forced` the done ones they asked to redo
        anyway; the fingerprints of what they read are already stored (`prepare_reprocess_inputs`, which the dialog
        runs in the background). With the curation in it, what does not depend on the curation is queued at once and
        the rest once the curation ends, planned again from what it left (which separations apply, which tracks
        exist), as the import does. After every step that ends, the steps that read its output are redone only if what
        they read changed."""
        first = reprocess_first_steps(stages)
        paths = WorkPaths(root)
        later = [stage for stage in stages if stage not in first]
        finished: set[str] = set()
        awaiting = [bool(later)]

        def enqueue() -> list[Job]:
            return self.run_full_pipeline(root, first, title, REPROCESS_LABEL).jobs

        def continuation(job: Job) -> list[Job] | PlannedContinuation | None:
            if job.status != JobStatus.DONE:
                if awaiting[0] and job.stage == CURATE_STEMS_STAGE:
                    awaiting[0] = False
                    return []
                return None
            finished.add(job.stage)
            has_curated = awaiting[0] and job.stage == CURATE_STEMS_STAGE
            if awaiting[0] and not has_curated:
                return None
            awaiting[0] = False
            kind, active = self.work_kind(root), self.queue.active_stages(root)
            redone, forced_now = frozenset(finished), set(forced) - finished

            def read_steps() -> list[str]:
                # Compares the content of what the steps read (audio included): never on the interface thread.
                return [stage for stage in plan_reprocess(paths, kind, active, redone=redone, forced=forced_now)
                        if stage not in declined]

            def enqueue_steps(steps: list[str]) -> list[Job] | None:
                if steps:
                    return self.run_full_pipeline(root, steps, title, REPROCESS_LABEL).jobs
                return [] if has_curated else None

            return PlannedContinuation(read_steps, enqueue_steps)

        return TaskRequest(root, title, lambda: translate("PipelineRunner", REPROCESS_LABEL), enqueue,
                           stages=tuple(stages), expected_stages=tuple(later), continuation=continuation)

    def run_remaining(self, root: Path) -> JobGroup | None:
        plan = self.remaining_plan(root)
        if not plan.steps:
            return None
        document = pipeline.read_work_document(WorkPaths(root))
        requests = [self.request(root, stage, document) for stage in plan.steps]
        return self.queue.enqueue_group(REMAINING_STEPS_LABEL, root, requests)

    def run_full_pipeline(self, root: Path, stages: list[str] | None = None, title: str = "",
                          label: str = IMPORT_WORK_LABEL) -> JobGroup:
        """The pipeline in order even with steps done (redone ones are copied to backups/ first). `stages` queues only
        those steps (the import first queues the ones that only need the audio); `title` is the work's while
        work.json does not exist yet."""
        document = pipeline.read_work_document(WorkPaths(root))
        if not document and title:
            document = {"title": title}
        steps = pipeline.import_steps(work_kind(document)) if stages is None else stages
        requests = [self.request(root, stage, document) for stage in steps]
        return self.queue.enqueue_group(label, root, requests)
