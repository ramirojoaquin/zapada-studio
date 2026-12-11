"""Queues pipeline steps of a work: a single one (run or redo), what is missing or the steps of the work.

The jobs panel, the Work panel of the work and the dialog that follows an import use it, so the arguments, the backup
copies and the "falling notes video" option come from a single place.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import Job, JobGroup, JobQueue, JobRequest
from zapada.app.tasks.step_labels import (
    CHANGE_MODE_LABEL,
    IMPORT_WORK_LABEL,
    REMAINING_STEPS_LABEL,
    SEPARATE_STEMS_LABEL,
    stage_label,
    task_heading,
)
from zapada.app.tasks.task_session import TaskRequest
from zapada.app.ui.live_text import translate
from zapada.errors import CodedError
from zapada.lyrics.document import REPLACE_EDITED_ARGUMENT
from zapada.works import pipeline
from zapada.works.media import MediaKind, work_kind
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.works.pipeline import RemainingPlan, StageState, StageStatus
from zapada.works.stages import IMPORT_SCORE_STAGE, LYRICS_STAGE, STRUCTURE_STAGE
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
        return JobRequest(stage_label(stage), arguments, stage, make_backup_hook(paths, stage),
                          str(document.get("title") or root.name))

    def run_stage(self, root: Path, stage: str, score_file: Path | None = None,
                  extra_arguments: tuple[str, ...] = ()) -> Job:
        request = self.request(root, stage, score_file=score_file, extra_arguments=extra_arguments)
        return self.queue.enqueue(request.label, request.arguments, root, request.stage, request.before_start,
                                  request.work_title)

    def stage_task(self, root: Path, stage: str, title: str, score_file: Path | None = None,
                   extra_arguments: tuple[str, ...] = ()) -> TaskRequest:
        """The action of running or redoing a step, ready for the progress dialog."""
        is_redo = self._is_redo(WorkPaths(root), stage, self.work_kind(root))
        return TaskRequest(root, title, lambda: task_heading(stage, is_redo),
                           lambda: [self.run_stage(root, stage, score_file=score_file,
                                                   extra_arguments=extra_arguments)],
                           stages=() if "--realign-verse" in extra_arguments else (stage,))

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
        """The "Separate instruments" action: the work becomes a band (work.json records it) and the separation, the
        transcription of the separated piano and the score are queued."""
        def enqueue() -> list[Job]:
            paths = WorkPaths(root)
            pipeline.record_mode(paths, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
            steps = pipeline.separation_steps(pipeline.is_lyrics_wanted(pipeline.read_work_document(paths)))
            group = self.run_full_pipeline(root, steps, title, SEPARATE_STEMS_LABEL)
            return group.jobs

        is_lyrics_wanted = pipeline.is_lyrics_wanted(pipeline.read_work_document(WorkPaths(root)))
        return TaskRequest(root, title, lambda: translate("TaskProgress", "Separating instruments"), enqueue,
                           stages=tuple(pipeline.separation_steps(is_lyrics_wanted)))

    def mode_change_task(self, root: Path, title: str, mode: str) -> TaskRequest:
        """"Change the mode" of an imported work: work.json records the new mode as the user's and the steps that
        depend on the mode are queued (pipeline.plan_mode_change, read again when queuing, with the mode already
        recorded). The separation is not redone."""
        def enqueue() -> list[Job]:
            paths = WorkPaths(root)
            kind = self.work_kind(root)
            steps = pipeline.plan_mode_change(paths, mode, kind).steps
            pipeline.record_mode(paths, ModeChoice(mode, CHOSEN_BY_USER))
            return self.run_full_pipeline(root, list(steps), title, CHANGE_MODE_LABEL).jobs if steps else []

        steps = pipeline.plan_mode_change(WorkPaths(root), mode, self.work_kind(root)).steps
        return TaskRequest(root, title, lambda: translate("TaskProgress", "Changing the mode"), enqueue,
                           stages=tuple(steps))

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
        steps = pipeline.pipeline_steps(work_kind(document)) if stages is None else stages
        requests = [self.request(root, stage, document) for stage in steps]
        return self.queue.enqueue_group(label, root, requests)
