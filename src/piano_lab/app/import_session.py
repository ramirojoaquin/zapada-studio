"""Una importación de principio a fin: bajar o leer el video (fetch) y el pipeline que corre solo a continuación.

La sesión junta los trabajos de la cola que forman la importación y arma de ellos la lista de filas que muestra
el diálogo de progreso. Las filas salen de los eventos de plan que manda cada trabajo (no hay lista fija): una
fuente nueva con otros pasos aparece sola. Mientras el pipeline no está encolado, sus pasos figuran pendientes.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, Signal

from piano_lab import pipeline
from piano_lab.app.jobs import (
    FINISHED_STEP_STATUSES, Job, JobQueue, JobRequest, JobStatus, StepProgress, StepStatus, ThroughputWindow,
    dependent_stages,
)
from piano_lab.app.pipeline_runner import PipelineRunner
from piano_lab.app.step_labels import stage_label, step_label
from piano_lab.media import MediaKind

logger = logging.getLogger(__name__)

FETCH_STAGE = "fetch"


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


@dataclass(frozen=True)
class NewWorkRequest:
    source: str
    name: str
    is_quick: bool
    includes_video: bool = False
    kind: MediaKind = MediaKind.VIDEO


@dataclass
class ImportRow:
    """Una fila del diálogo: el título de un trabajo (is_heading) o uno de sus pasos con su estado."""

    key: str
    label: str
    status: StepStatus = StepStatus.PENDING
    is_heading: bool = False
    job: Job | None = None
    step: StepProgress | None = None
    error: str = ""


def settled_status(job: Job, step: StepProgress) -> StepStatus:
    """El estado de un paso mirando también cómo terminó su trabajo: lo que nunca corrió no queda "pendiente"."""
    if step.status != StepStatus.PENDING:
        return step.status
    if job.status == JobStatus.DONE:
        return StepStatus.SKIPPED
    if job.status in (JobStatus.FAILED, JobStatus.CANCELLED):
        return StepStatus.CANCELLED
    return StepStatus.PENDING


JOB_STATUS_TO_STEP = {
    JobStatus.QUEUED: StepStatus.PENDING,
    JobStatus.RUNNING: StepStatus.RUNNING,
    JobStatus.DONE: StepStatus.DONE,
    JobStatus.FAILED: StepStatus.FAILED,
    JobStatus.CANCELLED: StepStatus.CANCELLED,
}


class ImportSession(QObject):
    """`changed` se emite cuando cambia algo que el diálogo muestra (un evento de un trabajo, el pipeline encolado)."""

    changed = Signal()

    def __init__(self, queue: JobQueue, runner: PipelineRunner, request: NewWorkRequest, title: str, root: Path,
                 fetch_job: Job, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.runner = runner
        self.request = request
        self.title = title
        self.root = root
        self.fetch_job = fetch_job
        self.jobs: list[Job] = [fetch_job]
        self.pending_stages: list[str] = pipeline.pipeline_steps(request.includes_video, request.kind)
        self.error = ""
        self.throughput = ThroughputWindow()
        queue.job_changed.connect(self._on_job_event)
        queue.job_finished.connect(self._on_job_event)

    def owns(self, job: Job) -> bool:
        return job in self.jobs

    def _on_job_event(self, job: Job) -> None:
        if not self.owns(job):
            return
        self.throughput.add(self.queue.clock(), self.overall_fraction())
        self.changed.emit()

    def update_work(self, root: Path, title: str) -> None:
        """Una importación sin nombre pasa a proyecto al terminar el fetch: la carpeta y el título cambian."""
        self.root, self.title = root, title
        self.changed.emit()

    def start_pipeline(self, root: Path) -> None:
        """Encola el pipeline completo como un grupo, igual que "Correr lo que falta"."""
        self.root = root
        try:
            group = self.runner.run_full_pipeline(root, self.request.includes_video)
        except (OSError, ValueError) as error:
            logger.error("No se pudo encolar el pipeline de %s: %s", root, error)
            self.error = str(error)
            self.changed.emit()
            return
        self.error = ""
        self.jobs.extend(group.jobs)
        self.pending_stages = []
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
        dependents = dependent_stages(job.stage)
        stale = [job] + [other for other in self.jobs
                         if other.status == JobStatus.CANCELLED and other.stage in dependents]
        try:
            requests: list[JobRequest] = [self.runner.request(self.root, other.stage) for other in stale]
        except (OSError, ValueError) as error:
            logger.error("No se pudo reintentar %s: %s", job.stage, error)
            self.error = str(error)
            self.changed.emit()
            return
        group = self.queue.enqueue_group(translate("PipelineRunner", "Remaining steps"), self.root, requests)
        self._replace(stale, group.jobs)

    def _replace(self, stale: list[Job], fresh: list[Job]) -> None:
        first = min(self.jobs.index(job) for job in stale)
        self.jobs = [job for job in self.jobs if job not in stale]
        self.jobs[first:first] = fresh
        self.error = ""
        self.changed.emit()

    @property
    def is_fetch_done(self) -> bool:
        return self.fetch_job.status == JobStatus.DONE

    @property
    def is_blocked(self) -> bool:
        """El fetch falló o se canceló: el pipeline no va a encolarse."""
        return self.fetch_job.status in (JobStatus.FAILED, JobStatus.CANCELLED)

    @property
    def is_active(self) -> bool:
        if any(job.is_active for job in self.jobs):
            return True
        return bool(self.pending_stages) and not self.is_blocked and not self.error

    @property
    def can_open(self) -> bool:
        return self.is_fetch_done

    def rows(self) -> list[ImportRow]:
        rows: list[ImportRow] = []
        for position, job in enumerate(self.jobs):
            rows.extend(self._job_rows(position, job))
        for stage in self.pending_stages:
            rows.append(self._pending_row(stage))
        return rows

    def _pending_row(self, stage: str) -> ImportRow:
        row = ImportRow(f"pending:{stage}", stage_label(stage))
        if self.is_blocked:
            row.status = StepStatus.CANCELLED
        elif self.error:
            row.status, row.error = StepStatus.FAILED, self.error
        return row

    def _job_rows(self, position: int, job: Job) -> list[ImportRow]:
        key = f"{position}:{job.stage}"
        if not job.steps:
            return [ImportRow(key, stage_label(job.stage), JOB_STATUS_TO_STEP[job.status], job=job,
                              error=job.error if job.status in (JobStatus.FAILED, JobStatus.CANCELLED) else "")]
        rows = [ImportRow(f"{key}:heading", stage_label(job.stage), is_heading=True, job=job)]
        for step in job.steps:
            rows.append(ImportRow(f"{key}:{step.id}", step_label(step.id), settled_status(job, step), job=job,
                                  step=step, error=step.error))
        self._assign_job_error(job, rows[1:])
        return rows

    @staticmethod
    def _assign_job_error(job: Job, rows: list[ImportRow]) -> None:
        """Un proceso que falló sin marcar ningún paso (murió entre dos pasos): el error va al primero sin hacer."""
        if job.status != JobStatus.FAILED or job.failed_step is not None:
            return
        target = next((row for row in rows if row.status not in FINISHED_STEP_STATUSES), None)
        if target is not None:
            target.status, target.error = StepStatus.FAILED, job.error

    def step_rows(self) -> list[ImportRow]:
        return [row for row in self.rows() if not row.is_heading]

    def counts(self) -> tuple[int, int]:
        """(pasos terminados, pasos del plan): lo que todavía no mandó su plan cuenta como un paso."""
        rows = self.step_rows()
        return sum(row.status in FINISHED_STEP_STATUSES for row in rows), len(rows)

    @property
    def has_failure(self) -> bool:
        return any(row.status == StepStatus.FAILED for row in self.step_rows())

    def failed_row(self) -> ImportRow | None:
        return next((row for row in self.step_rows() if row.status == StepStatus.FAILED), None)

    def overall_fraction(self) -> float:
        """Promedio pesado por el plan de etapas (STAGES_BY_ID): lo que falta encolar cuenta cero."""
        weights = [pipeline.STAGES_BY_ID[job.stage].weight if job.stage in pipeline.STAGES_BY_ID else 1.0
                   for job in self.jobs]
        weights += [pipeline.STAGES_BY_ID[stage].weight for stage in self.pending_stages]
        total = sum(weights) or 1.0
        done = sum(weight * (job.overall_fraction() or 0.0) for weight, job in zip(weights, self.jobs))
        return done / total

    def elapsed(self, now: float) -> float | None:
        starts = [job.started_at for job in self.jobs if job.started_at is not None]
        if not starts:
            return None
        ends = [job.finished_at for job in self.jobs if job.finished_at is not None]
        end = now if self.is_active or not ends else max(ends)
        return end - min(starts)

    def remaining(self, now: float) -> float | None:
        return self.throughput.remaining(now) if self.is_active else None
