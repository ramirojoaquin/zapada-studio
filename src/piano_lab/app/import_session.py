"""Una importación de principio a fin: bajar o leer el video (fetch) y el pipeline que corre solo a continuación.

Es una TaskSession (task_session.py) con el fetch y los pasos que se encolan cuando este avisa que el audio está
listo o termina. Mientras los pasos no están encolados figuran pendientes en el diálogo.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject

from piano_lab import pipeline
from piano_lab.app.jobs import Job, JobQueue, JobStatus
from piano_lab.app.pipeline_runner import PipelineRunner
from piano_lab.app.task_session import TaskSession
from piano_lab.errors import NO_ERROR, CodedError, ErrorInfo
from piano_lab.media import MediaKind
from piano_lab.modes import CHOSEN_BY_USER, MODE_DETECT, ModeChoice, mode_value
from piano_lab.work import WorkPaths

logger = logging.getLogger(__name__)

FETCH_STAGE = "fetch"
# Pasos cuyo resultado decide qué se encola a continuación (la detección elige el modo, la separación habilita al piano).
FOLLOW_UP_STAGES = ("detect-mode", "separate-stems")


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


@dataclass(frozen=True)
class NewWorkRequest:
    source: str
    name: str
    is_quick: bool
    kind: MediaKind = MediaKind.VIDEO
    mode: str = MODE_DETECT


class ImportSession(TaskSession):
    def __init__(self, queue: JobQueue, runner: PipelineRunner, request: NewWorkRequest, title: str, root: Path,
                 fetch_job: Job, parent: QObject | None = None) -> None:
        super().__init__(queue, runner, lambda: translate("TaskProgress", "Importing work"), title, root,
                         [fetch_job], parent)
        self.request = request
        self.fetch_job = fetch_job
        self.pending_stages = pipeline.import_steps(request.kind, request.mode)
        self.awaiting_stages: set[str] = set()
        self.is_promotion_pending = False
        self.final_label = lambda: translate("TaskProgress", "Open work")

    def update_work(self, root: Path, title: str) -> None:
        """Una importación sin nombre pasa a proyecto al terminar el fetch: la carpeta y el título cambian."""
        self.root, self.title = root, title
        self.changed.emit()

    def start_early_pipeline(self) -> None:
        """El fetch avisó que el audio está listo: los pasos que solo necesitan audio.wav se encolan ya, mientras
        el video sigue bajando. El resto se encola al terminar el fetch (`start_pipeline`)."""
        self._enqueue_stages([stage for stage in self.pending_stages
                              if pipeline.STAGES_BY_ID[stage].needs_only_audio])

    def start_pipeline(self, root: Path | None = None) -> None:
        """Encola lo que falta del pipeline como un grupo, igual que "Correr lo que falta"."""
        if root is not None:
            self.root = root
        self._record_requested_mode()
        self._enqueue_stages(list(self.pending_stages))

    def _record_requested_mode(self) -> None:
        """Un modo elegido a mano se anota en obra.json antes de encolar; con "detectar" lo anota la detección."""
        if self.request.mode == MODE_DETECT or self.request.kind in (MediaKind.MIDI, MediaKind.SCORE):
            return
        try:
            pipeline.record_mode(WorkPaths(self.root), ModeChoice(self.request.mode, CHOSEN_BY_USER))
        except (OSError, CodedError) as error:
            logger.error("No se pudo guardar el modo de %s: %s", self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()

    def continue_after(self, job: Job) -> None:
        """Un trabajo de este import terminó: si fue la detección o la separación, encola lo que sigue según lo que
        salió (modo detectado, piano separado con sonido)."""
        if job.stage not in self.awaiting_stages or job.is_active:
            return
        self.awaiting_stages.discard(job.stage)
        if job.status != JobStatus.DONE:
            return
        paths = WorkPaths(self.root)
        if job.stage == "detect-mode":
            follow_up = pipeline.steps_after_detection(mode_value(pipeline.read_work_document(paths)))
        else:
            follow_up = pipeline.steps_after_separation(paths)
        self.pending_stages.extend(stage for stage in follow_up if stage not in self.pending_stages)
        self._enqueue_stages(follow_up)

    @property
    def has_follow_up(self) -> bool:
        return bool(self.awaiting_stages)

    def _enqueue_stages(self, stages: list[str]) -> None:
        if not stages:
            return
        try:
            group = self.runner.run_full_pipeline(self.root, stages, self.title)
        except (OSError, ValueError, CodedError) as error:
            logger.error("No se pudo encolar el pipeline de %s: %s", self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()
            return
        self.error = NO_ERROR
        self.jobs.extend(group.jobs)
        self.awaiting_stages.update(stage for stage in stages if stage in FOLLOW_UP_STAGES)
        self.pending_stages = [stage for stage in self.pending_stages if stage not in stages]
        self.changed.emit()

    def retry(self, job: Job | None) -> None:
        """Reintenta el fetch, o el paso que falló del pipeline junto con lo que dependía de él y no corrió."""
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
        """El fetch falló o se canceló: el pipeline no va a encolarse."""
        return self.fetch_job.status in (JobStatus.FAILED, JobStatus.CANCELLED)

    @property
    def can_finish(self) -> bool:
        """Mientras la obra espera pasar a proyecto (su carpeta todavía se va a mover) no se puede abrir."""
        return self.is_fetch_done and not self.is_promotion_pending
