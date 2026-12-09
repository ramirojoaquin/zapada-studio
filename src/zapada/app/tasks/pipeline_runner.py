"""Encola pasos del pipeline de una obra: uno solo (correr o rehacer), lo que falta o los pasos de la obra.

Lo usan el panel de trabajos, el panel Work de la obra y el diálogo que sigue a una importación, así los
argumentos, las copias de respaldo y la opción "video de notas que caen" salen de un solo lugar.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import Job, JobGroup, JobQueue, JobRequest
from zapada.app.tasks.step_labels import (
    IMPORT_WORK_LABEL,
    REMAINING_STEPS_LABEL,
    SEPARATE_STEMS_LABEL,
    stage_label,
    task_heading,
)
from zapada.app.tasks.task_session import TaskRequest
from zapada.errors import CodedError
from zapada.lyrics.document import REPLACE_EDITED_ARGUMENT
from zapada.works import pipeline
from zapada.works.media import MediaKind, work_kind
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.works.pipeline import RemainingPlan, StageState, StageStatus
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

LYRICS_STAGE = "lyrics"
CHORDS_STAGE = "chords"
STRUCTURE_STAGE = "structure"


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def make_backup_hook(paths: WorkPaths, stage: str):
    """Antes de arrancar, copia a backups/ lo que el paso va a reemplazar (si hay algo); un OSError hace fallar el
    trabajo sin correrlo."""
    def back_up(job: Job) -> None:
        target = pipeline.backup_outputs(paths, stage)
        if target is not None:
            job.log += translate("PipelineRunner", "Previous results copied to {path}").format(path=target) + "\n"
            logger.info("Trabajo %s: copia previa en %s", job.id, target)

    return back_up


class PipelineRunner(QObject):
    def __init__(self, queue: JobQueue, settings: AppSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.settings = settings

    def work_kind(self, root: Path) -> MediaKind:
        return work_kind(pipeline.read_work_document(WorkPaths(root)))

    def states(self, root: Path) -> dict[str, StageState]:
        return pipeline.derive_stage_states(WorkPaths(root), self.work_kind(root))

    def remaining_plan(self, root: Path) -> RemainingPlan:
        return pipeline.plan_remaining(self.states(root), self.queue.active_stages(root))

    def request(self, root: Path, stage: str, document: dict | None = None, score_file: Path | None = None,
                extra_arguments: tuple[str, ...] = ()) -> JobRequest:
        paths = WorkPaths(root)
        document = pipeline.read_work_document(paths) if document is None else document
        if stage == "import-score":
            if score_file is None:
                raise CodedError("score-file-required")
            arguments = ["import-score", str(score_file), str(paths.transcription_dir)]
        else:
            is_redo = pipeline.derive_stage_state(paths, stage, True).status in (StageStatus.DONE,
                                                                                 StageStatus.OUTDATED)
            arguments = pipeline.stage_arguments(stage, paths, document, is_redo) + list(extra_arguments)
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
        """La acción de correr o rehacer un paso, lista para el diálogo de progreso."""
        is_redo = pipeline.derive_stage_state(WorkPaths(root), stage, self.work_kind(root)).status in (
            StageStatus.DONE, StageStatus.OUTDATED)
        return TaskRequest(root, title, lambda: task_heading(stage, is_redo),
                           lambda: [self.run_stage(root, stage, score_file=score_file, extra_arguments=extra_arguments)],
                           stages=() if "--realign-verse" in extra_arguments else (stage,))

    def tempo_task(self, root: Path, title: str, bpm: float, on_finish=None) -> TaskRequest:
        """Cambiar el tempo de una obra de partitura: reescribe el MIDI y las notas y vuelve a renderizar el audio. El
        trabajo cuenta como una importación de partitura para la cola (usa los mismos archivos)."""
        label = stage_label("import-score")
        return TaskRequest(
            root, title, lambda: translate("TaskProgress", "Changing the tempo to {bpm} beats per minute").format(
                bpm=f"{bpm:g}"),
            lambda: [self.queue.enqueue(label, ["set-tempo", str(root), f"{bpm:g}"], root, "import-score", None,
                                        title)],
            final_label=lambda: translate("TaskProgress", "Reload the work"), on_finish=on_finish,
            finishes_itself=True)

    def remaining_task(self, root: Path, title: str) -> TaskRequest:
        """La acción de completar lo que falta de la obra, lista para el diálogo de progreso."""
        def enqueue() -> list[Job]:
            group = self.run_remaining(root)
            return group.jobs if group is not None else []

        return TaskRequest(root, title, lambda: translate("PipelineRunner", REMAINING_STEPS_LABEL), enqueue,
                           stages=tuple(self.remaining_plan(root).steps))

    def separate_task(self, root: Path, title: str) -> TaskRequest:
        """La acción "Separar instrumentos": la obra pasa a banda (lo anota obra.json) y se encola la separación, la
        transcripción del piano separado y la partitura."""
        def enqueue() -> list[Job]:
            paths = WorkPaths(root)
            pipeline.record_mode(paths, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
            steps = pipeline.separation_steps(pipeline.is_lyrics_wanted(pipeline.read_work_document(paths)))
            group = self.run_full_pipeline(root, steps, title, SEPARATE_STEMS_LABEL)
            return group.jobs

        is_lyrics_wanted = pipeline.is_lyrics_wanted(pipeline.read_work_document(WorkPaths(root)))
        return TaskRequest(root, title, lambda: translate("TaskProgress", "Separating instruments"), enqueue,
                           stages=tuple(pipeline.separation_steps(is_lyrics_wanted)))

    def run_remaining(self, root: Path) -> JobGroup | None:
        plan = self.remaining_plan(root)
        if not plan.steps:
            return None
        document = pipeline.read_work_document(WorkPaths(root))
        requests = [self.request(root, stage, document) for stage in plan.steps]
        return self.queue.enqueue_group(REMAINING_STEPS_LABEL, root, requests)

    def run_full_pipeline(self, root: Path, stages: list[str] | None = None, title: str = "",
                          label: str = IMPORT_WORK_LABEL) -> JobGroup:
        """El pipeline en orden aunque haya pasos hechos (los rehechos se copian antes a backups/). `stages` encola solo
        esos pasos (la importación encola primero los que solo necesitan el audio); `title` es el de la obra mientras
        obra.json todavía no existe."""
        document = pipeline.read_work_document(WorkPaths(root))
        if not document and title:
            document = {"title": title}
        steps = pipeline.pipeline_steps(work_kind(document)) if stages is None else stages
        requests = [self.request(root, stage, document) for stage in steps]
        return self.queue.enqueue_group(label, root, requests)
