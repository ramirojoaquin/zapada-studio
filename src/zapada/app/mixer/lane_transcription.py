"""El estado de las notas de un carril de la vista multipista según la cola de trabajos (sin interfaz).

La transcripción de todas las pistas corre al importar (transcribe-tracks, un grupo de pasos `track:<pista>` por
parte); una parte también se transcribe sola (transcribe-track, o la etapa del piano). Vale el trabajo más reciente
de los 2 que tocan la parte:

- en cola: el trabajo espera, o corre pero todavía no empezó ningún paso de esa parte;
- transcribiendo: con el avance real de los pasos de la parte (pesados como en el plan);
- falló: un paso de la parte falló, o falló su trabajo propio;
- con notas: la parte tiene su archivo de notas;
- faltante: sin notas y sin trabajo (obras importadas antes, o una unidad confirmada después de importar).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from zapada.app.tasks.jobs import FINISHED_STEP_STATUSES, Job, JobStatus, StepProgress, StepStatus
from zapada.errors import NO_ERROR, ErrorInfo
from zapada.transcription.tracks_transcription import GROUP_PREFIX
from zapada.works.parts import Part


class LaneNotes(Enum):
    HAS_NOTES = "has-notes"
    QUEUED = "queued"
    RUNNING = "running"
    FAILED = "failed"
    MISSING = "missing"


@dataclass(frozen=True)
class LaneTranscription:
    state: LaneNotes
    fraction: float = 0.0
    error: ErrorInfo = NO_ERROR


def _part_steps(job: Job, track: str) -> list[StepProgress]:
    group = f"{GROUP_PREFIX}{track}"
    return [step for step in job.steps if step.group == group]


def _steps_state(job: Job, steps: list[StepProgress]) -> LaneTranscription | None:
    failed = next((step for step in steps if step.status == StepStatus.FAILED), None)
    if failed is not None:
        return LaneTranscription(LaneNotes.FAILED, error=failed.error if failed.error != NO_ERROR else job.error)
    if not job.is_active or all(step.status in FINISHED_STEP_STATUSES for step in steps):
        return None
    if job.status == JobStatus.QUEUED or all(step.status == StepStatus.PENDING for step in steps):
        return LaneTranscription(LaneNotes.QUEUED)
    total = sum(step.weight for step in steps)
    done = sum(step.weight * (step.fraction or 0.0) for step in steps)
    return LaneTranscription(LaneNotes.RUNNING, done / total if total > 0 else 0.0)


def _own_job_state(job: Job) -> LaneTranscription | None:
    if job.status == JobStatus.QUEUED:
        return LaneTranscription(LaneNotes.QUEUED)
    if job.status == JobStatus.RUNNING:
        return LaneTranscription(LaneNotes.RUNNING, job.overall_fraction() or 0.0)
    if job.status == JobStatus.FAILED:
        return LaneTranscription(LaneNotes.FAILED, error=job.error)
    return None


def read_lane_transcription(part: Part, own_job: Job | None, tracks_job: Job | None) -> LaneTranscription:
    """El estado del carril de `part`: `own_job` es el último trabajo que transcribe solo esa parte y `tracks_job`
    el último transcribe-tracks de la obra (cualquiera puede faltar)."""
    candidates = [job for job in (own_job, tracks_job) if job is not None]
    for job in sorted(candidates, key=lambda job: job.id, reverse=True):
        if job is tracks_job:
            steps = _part_steps(job, part.track)
            if not steps:
                continue
            state = _steps_state(job, steps)
        else:
            state = _own_job_state(job)
        if state is not None:
            return state
        break
    return LaneTranscription(LaneNotes.HAS_NOTES if part.has_notes else LaneNotes.MISSING)
