"""Encola pasos del pipeline de una obra: uno solo (correr o rehacer), lo que falta o el pipeline completo.

Lo usan el panel de trabajos, el panel Work de la obra y el diálogo que sigue a una importación, así los
argumentos, las copias de respaldo y la opción "video de notas que caen" salen de un solo lugar.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, Signal

from piano_lab import pipeline
from piano_lab.app.jobs import Job, JobGroup, JobQueue, JobRequest
from piano_lab.app.settings import AppSettings
from piano_lab.app.step_labels import FULL_PIPELINE_LABEL, REMAINING_STEPS_LABEL, stage_label
from piano_lab.media import MediaKind, work_kind
from piano_lab.pipeline import RemainingPlan, StageState, StageStatus
from piano_lab.work import WorkPaths

logger = logging.getLogger(__name__)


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
    """includes_video_changed(root, value) avisa a las otras vistas que muestran la misma opción."""

    includes_video_changed = Signal(object, bool)

    def __init__(self, queue: JobQueue, settings: AppSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.settings = settings

    def work_kind(self, root: Path) -> MediaKind:
        return work_kind(pipeline.read_work_document(WorkPaths(root)))

    def includes_video(self, root: Path) -> bool:
        """Solo un video tiene notas que caen: un audio o un MIDI nunca las incluye."""
        if self.work_kind(root) != MediaKind.VIDEO:
            return False
        stored = self.settings.work_falling_notes(root)
        return pipeline.has_video_outputs(WorkPaths(root)) if stored is None else stored

    def set_includes_video(self, root: Path, value: bool) -> None:
        if self.settings.work_falling_notes(root) == value:
            return
        self.settings.set_work_falling_notes(root, value)
        self.includes_video_changed.emit(root, value)

    def states(self, root: Path) -> dict[str, StageState]:
        return pipeline.derive_stage_states(WorkPaths(root), self.includes_video(root), self.work_kind(root))

    def remaining_plan(self, root: Path) -> RemainingPlan:
        return pipeline.plan_remaining(self.states(root), self.queue.active_stages(root))

    def request(self, root: Path, stage: str, document: dict | None = None, pdf: Path | None = None,
                extra_arguments: tuple[str, ...] = ()) -> JobRequest:
        paths = WorkPaths(root)
        document = pipeline.read_work_document(paths) if document is None else document
        if stage == "pdf2midi":
            if pdf is None:
                raise ValueError("pdf2midi necesita el PDF de la partitura")
            arguments = ["pdf2midi", str(pdf), str(paths.transcription_dir)]
        else:
            is_redo = pipeline.derive_stage_state(paths, stage, True).status in (StageStatus.DONE,
                                                                                 StageStatus.OUTDATED)
            arguments = pipeline.stage_arguments(stage, paths, document, is_redo) + list(extra_arguments)
        return JobRequest(stage_label(stage), arguments, stage, make_backup_hook(paths, stage),
                          str(document.get("title") or root.name))

    def run_stage(self, root: Path, stage: str, pdf: Path | None = None,
                  extra_arguments: tuple[str, ...] = ()) -> Job:
        request = self.request(root, stage, pdf=pdf, extra_arguments=extra_arguments)
        return self.queue.enqueue(request.label, request.arguments, root, request.stage, request.before_start,
                                  request.work_title)

    def run_remaining(self, root: Path) -> JobGroup | None:
        plan = self.remaining_plan(root)
        if not plan.steps:
            return None
        document = pipeline.read_work_document(WorkPaths(root))
        requests = [self.request(root, stage, document) for stage in plan.steps]
        return self.queue.enqueue_group(REMAINING_STEPS_LABEL, root, requests)

    def run_full_pipeline(self, root: Path, include_video: bool, stages: list[str] | None = None,
                          title: str = "") -> JobGroup:
        """El pipeline en orden aunque haya pasos hechos (los rehechos se copian antes a backups/). `stages` encola solo
        esos pasos (la importación encola primero los que solo necesitan el audio); `title` es el de la obra mientras
        obra.json todavía no existe."""
        self.set_includes_video(root, include_video)
        document = pipeline.read_work_document(WorkPaths(root))
        if not document and title:
            document = {"title": title}
        steps = pipeline.pipeline_steps(include_video, work_kind(document)) if stages is None else stages
        requests = [self.request(root, stage, document) for stage in steps]
        return self.queue.enqueue_group(FULL_PIPELINE_LABEL, root, requests)
