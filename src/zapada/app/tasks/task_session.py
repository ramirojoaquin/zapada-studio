"""Una acción del usuario seguida de principio a fin: los trabajos de la cola que la forman y las filas que muestra
el diálogo de progreso (task_progress.py).

Sirve a cualquier acción que encole trabajos: generar la partitura, rehacer un paso, completar lo que falta, importar
el PDF de una partitura. Las filas salen de los eventos de plan que manda cada trabajo (no hay lista fija). La
importación de una obra (import_session.py) la extiende con el fetch y el pipeline que corre solo a continuación.
"""
from __future__ import annotations

import logging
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
from zapada.app.tasks.step_groups import StepGroup, job_groups
from zapada.app.tasks.step_labels import REMAINING_STEPS_LABEL, stage_row_label
from zapada.app.ui.live_text import Text, resolve_text
from zapada.errors import NO_ERROR, CodedError, ErrorInfo
from zapada.works import pipeline

if TYPE_CHECKING:
    from zapada.app.tasks.pipeline_runner import PipelineRunner

logger = logging.getLogger(__name__)


@dataclass
class TaskRequest:
    """Lo que hace falta para abrir el diálogo de una acción: qué encolar y qué ofrecer al terminar.

    `enqueue` encola y devuelve los trabajos (vacío si no había nada que hacer). `final_label` es el texto del botón
    final del diálogo y `on_finish` lo que hace; con `finishes_itself` se ejecuta solo cuando todo terminó bien.
    `stages` son los pasos que la acción va a rehacer desde cero: la ventana principal los mira antes de encolar para
    no pisar una letra corregida sin preguntar."""

    root: Path
    title: str
    heading: Text
    enqueue: Callable[[], list[Job]]
    final_label: Text | None = None
    on_finish: Callable[[], None] | None = None
    finishes_itself: bool = False
    stages: tuple[str, ...] = ()


@dataclass
class TaskRow:
    """Una fila del diálogo: un grupo de pasos de un trabajo (docs/app.md), o un trabajo sin plan todavía."""

    key: str
    label: str
    status: StepStatus = StepStatus.PENDING
    job: Job | None = None
    group: StepGroup | None = None
    error: ErrorInfo = NO_ERROR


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
    """`changed` se emite cuando cambia algo que el diálogo muestra (un evento de un trabajo, un error al encolar)."""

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
        # Pasos anunciados que todavía no se pueden encolar (dependen de una decisión o de un resultado): figuran
        # pendientes al final de la lista y la cuenta se ajusta cuando se reemplazan por los reales.
        self.expected_stages: list[str] = []
        self.error = NO_ERROR
        self.final_label: Text | None = None
        self.on_finish: Callable[[], None] | None = None
        self.finishes_itself = False
        self.has_finished = False
        self.throughput = ThroughputWindow()
        queue.job_changed.connect(self._on_job_event)
        queue.job_finished.connect(self._on_job_event)

    @classmethod
    def from_request(cls, queue: JobQueue, runner: PipelineRunner, request: TaskRequest, jobs: list[Job],
                     parent: QObject | None = None) -> TaskSession:
        session = cls(queue, runner, request.heading, request.title, request.root, jobs, parent)
        session.final_label = request.final_label
        session.on_finish = request.on_finish
        session.finishes_itself = request.finishes_itself
        return session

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
        """Si el botón final se puede usar ahora (la importación espera a que la obra cambie de carpeta)."""
        return True

    @property
    def is_succeeded(self) -> bool:
        return bool(self.jobs) and not self.is_active and all(job.status == JobStatus.DONE for job in self.jobs)

    def finish(self) -> None:
        """Hace lo que el botón final ofrece (abrir la obra, ver la partitura, guardar la exportación)."""
        self.has_finished = True
        if self.on_finish is not None:
            self.on_finish()

    def retry(self, job: Job | None) -> None:
        """Reintenta el paso que falló junto con lo que dependía de él y no corrió."""
        if job is None:
            return
        dependents = dependent_stages(job.stage)
        stale = [job] + [other for other in self.jobs
                         if other.status == JobStatus.CANCELLED and other.stage in dependents]
        try:
            requests = [self.runner.request(self.root, other.stage) for other in stale]
        except (OSError, ValueError, CodedError) as error:
            logger.error("No se pudo reintentar %s: %s", job.stage, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()
            return
        group = self.queue.enqueue_group(REMAINING_STEPS_LABEL, self.root, requests)
        self._replace(stale, group.jobs)

    def _replace(self, stale: list[Job], fresh: list[Job]) -> None:
        first = min(self.jobs.index(job) for job in stale)
        self.jobs = [job for job in self.jobs if job not in stale]
        self.jobs[first:first] = fresh
        self.error = NO_ERROR
        self.changed.emit()

    @property
    def is_blocked(self) -> bool:
        """Algo previo falló o se canceló y lo que sigue no va a encolarse."""
        return False

    @property
    def is_active(self) -> bool:
        if any(job.is_active for job in self.jobs):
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
        return rows

    def _expected_row(self, stage: str) -> TaskRow:
        """Un anunciado que ya no va a correr (la tarea terminó o se frenó sin encolarlo) figura como no corrido."""
        row = self._pending_row(stage)
        row.key = f"expected:{stage}"
        if not self.is_active and row.status == StepStatus.PENDING:
            row.status = StepStatus.CANCELLED
        return row

    def _pending_row(self, stage: str) -> TaskRow:
        row = TaskRow(f"pending:{stage}", stage_row_label(stage))
        if self.is_blocked:
            row.status = StepStatus.CANCELLED
        elif self.error:
            row.status, row.error = StepStatus.FAILED, self.error
        return row

    def _job_rows(self, position: int, job: Job) -> list[TaskRow]:
        key = f"{position}:{job.stage}"
        if not job.steps:
            return [TaskRow(key, stage_row_label(job.stage), JOB_STATUS_TO_STEP[job.status], job=job,
                            error=job.error if job.status in (JobStatus.FAILED, JobStatus.CANCELLED) else NO_ERROR)]
        return [TaskRow(f"{key}:{group.id}", group.label, group.status, job=job, group=group,
                        error=group.error)
                for group in job_groups(job) if group.visible_steps]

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
        """Promedio pesado por el plan de etapas (STAGES_BY_ID): lo que falta encolar cuenta cero."""
        weights = [pipeline.STAGES_BY_ID[job.stage].weight if job.stage in pipeline.STAGES_BY_ID else 1.0
                   for job in self.jobs]
        weights += [pipeline.STAGES_BY_ID[stage].weight for stage in (*self.pending_stages, *self.expected_stages)]
        total = sum(weights) or 1.0
        done = sum(weight * (job.overall_fraction() or 0.0) for weight, job in zip(weights, self.jobs, strict=False))
        return done / total

    def elapsed(self, now: float) -> float | None:
        return elapsed_of(self.jobs, self.is_active, now)

    def remaining(self, now: float) -> float | None:
        return self.throughput.remaining(now) if self.is_active else None
