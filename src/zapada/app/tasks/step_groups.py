"""Pasos agrupados para la interfaz: el único lugar que decide qué filas ve el usuario (docs/app.md).

Cada CLI declara en su plan a qué grupo pertenece cada paso (evento `plan`, campo `group`); acá se juntan los pasos de
un trabajo en `StepGroup`, con un estado, una barra y un error propios. La ventana de importación y el panel de
trabajos muestran grupos; los pasos sueltos quedan para desplegar. Un paso sin grupo es un grupo de un solo paso.
"""
from __future__ import annotations

from dataclasses import dataclass

from zapada.app.tasks.jobs import FINISHED_STEP_STATUSES, Job, JobStatus, StepProgress, StepStatus
from zapada.app.tasks.step_labels import group_label
from zapada.errors import NO_ERROR, ErrorInfo

# Pasos internos: no se muestran (ni se despliegan), pero cuentan para el estado y la falla de su grupo.
INTERNAL_STEPS = frozenset({"work-file"})
# Pasos que bajan bytes a la vez: su barra es una sola, sobre los bytes de todos juntos.
POOLED_BYTE_STEPS = frozenset({"download-video", "download-audio"})


def settled_status(job: Job, step: StepProgress) -> StepStatus:
    """El estado de un paso mirando también cómo terminó su trabajo: lo que nunca corrió no queda "pendiente"."""
    if step.status != StepStatus.PENDING:
        return step.status
    if job.status == JobStatus.DONE:
        return StepStatus.SKIPPED
    if job.status in (JobStatus.FAILED, JobStatus.CANCELLED):
        return StepStatus.CANCELLED
    return StepStatus.PENDING


@dataclass
class PooledBytes:
    done: float
    total: float
    rate: float | None


@dataclass
class StepGroup:
    id: str
    job: Job
    steps: list[StepProgress]
    statuses: list[StepStatus]
    failed_step_id: str = ""
    error: ErrorInfo = NO_ERROR

    @property
    def visible_steps(self) -> list[StepProgress]:
        return [step for step in self.steps if step.id not in INTERNAL_STEPS]

    @property
    def subject(self) -> dict:
        """El último evento subject de sus pasos (qué separa o qué instrumento lee), o vacío."""
        return next((step.subject for step in reversed(self.steps) if step.subject), {})

    @property
    def label(self) -> str:
        return group_label(self.id, self.subject)

    @property
    def status(self) -> StepStatus:
        """Falló si falló un paso; terminó si terminaron todos; corre si alguno corre o si ya empezó y falta alguno."""
        statuses = set(self.statuses)
        if StepStatus.FAILED in statuses:
            return StepStatus.FAILED
        if statuses <= set(FINISHED_STEP_STATUSES):
            return StepStatus.SKIPPED if statuses == {StepStatus.SKIPPED} else StepStatus.DONE
        if StepStatus.RUNNING in statuses:
            return StepStatus.RUNNING
        if StepStatus.CANCELLED in statuses:
            return StepStatus.CANCELLED
        if statuses & set(FINISHED_STEP_STATUSES):
            return StepStatus.RUNNING
        return StepStatus.PENDING

    @property
    def running_steps(self) -> list[StepProgress]:
        return [step for step in self.steps if step.status == StepStatus.RUNNING]

    @property
    def current_step(self) -> StepProgress | None:
        running = self.running_steps
        return max(running, key=lambda step: step.started_at or 0.0) if running else None

    def pooled_bytes(self) -> PooledBytes | None:
        """Bytes de los pasos de descarga juntos, o None si no hay uno corriendo o alguno todavía no sabe su total."""
        pool = [step for step in self.steps if step.id in POOLED_BYTE_STEPS]
        if not pool or not any(step.status == StepStatus.RUNNING for step in pool):
            return None
        done = total = 0.0
        rates: list[float] = []
        for step in pool:
            if step.status in FINISHED_STEP_STATUSES:
                if step.status == StepStatus.DONE and step.total:
                    done += step.total
                    total += step.total
                continue
            if not step.total or step.unit != "bytes":
                return None
            done += step.done or 0.0
            total += step.total
            if step.rate:
                rates.append(step.rate)
        return PooledBytes(done, total, sum(rates) or None)

    @property
    def fraction(self) -> float | None:
        """Promedio pesado por el plan de los pasos; los que bajan bytes juntos pesan por sus bytes. None si el
        grupo no empezó (la barra queda vacía) o ninguno de sus pasos sabe su total."""
        if self.status in FINISHED_STEP_STATUSES:
            return 1.0
        total_weight = sum(step.weight for step in self.steps)
        if total_weight <= 0 or self.status == StepStatus.PENDING:
            return None
        pooled = self.pooled_bytes()
        pool_ids = {step.id for step in self.steps if step.id in POOLED_BYTE_STEPS} if pooled is not None else set()
        done_weight = 0.0
        has_progress = pooled is not None
        for step in self.steps:
            if step.id in pool_ids:
                continue
            has_progress = has_progress or step.status in FINISHED_STEP_STATUSES or step.fraction is not None
            done_weight += step.weight * (1.0 if step.status in FINISHED_STEP_STATUSES else (step.fraction or 0.0))
        if pooled is not None and pooled.total > 0:
            pool_weight = sum(step.weight for step in self.steps if step.id in pool_ids)
            done_weight += pool_weight * min(1.0, pooled.done / pooled.total)
        return done_weight / total_weight if has_progress else None

    @property
    def started_at(self) -> float | None:
        starts = [step.started_at for step in self.steps if step.started_at is not None]
        return min(starts) if starts else None

    @property
    def finished_at(self) -> float | None:
        if self.status not in (StepStatus.DONE, StepStatus.FAILED):
            return None
        ends = [step.finished_at for step in self.steps if step.finished_at is not None]
        return max(ends) if ends else None

    def duration(self, now: float) -> float | None:
        start = self.started_at
        if start is None:
            return None
        end = self.finished_at
        return (end if end is not None else now) - start

    def remaining_at(self, now: float) -> float | None:
        """El restante que informa el paso que corre (el mayor si corren varios); None si ninguno informa."""
        values = [value for step in self.running_steps if (value := step.remaining_at(now)) is not None]
        return max(values) if values else None


def job_groups(job: Job) -> list[StepGroup]:
    """Los grupos del plan de un trabajo, en el orden en que aparece cada uno. Un proceso que falló sin marcar ningún
    paso (murió entre dos pasos) deja su error en el primer grupo sin terminar."""
    order: list[str] = []
    members: dict[str, list[StepProgress]] = {}
    for step in job.steps:
        group_id = step.group or step.id
        if group_id not in members:
            order.append(group_id)
            members[group_id] = []
        members[group_id].append(step)
    groups = []
    for group_id in order:
        steps = members[group_id]
        group = StepGroup(group_id, job, steps, [settled_status(job, step) for step in steps])
        failed = next((step for step in steps if step.status == StepStatus.FAILED), None)
        if failed is not None:
            group.failed_step_id, group.error = failed.id, failed.error
        groups.append(group)
    if job.status == JobStatus.FAILED and job.failed_step is None:
        target = next((group for group in groups if group.status not in FINISHED_STEP_STATUSES), None)
        if target is not None:
            position = next(index for index, status in enumerate(target.statuses) if status not in FINISHED_STEP_STATUSES)
            target.statuses[position] = StepStatus.FAILED
            target.failed_step_id, target.error = target.steps[position].id, job.error
    return groups
