"""The notes state of a lane of the multitrack view according to the job queue (no interface).

The transcription of all the tracks runs on import (transcribe-tracks, one group of steps `track:<track>` per part);
a part is also transcribed on its own (transcribe-track, or the piano stage). The most recent of the 2 jobs that
touch the part counts:

- queued: the job waits, or runs but has not started any step of that part yet;
- transcribing: with the real progress of the part's steps (weighted as in the plan);
- failed: a step of the part failed, or its own job failed;
- with notes: the part has its notes file;
- missing: no notes and no job (works imported earlier, or a unit confirmed after importing).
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
    """The state of the lane of `part`: `own_job` is the last job that transcribes only that part and `tracks_job` the
    last transcribe-tracks of the work (either may be missing)."""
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
