"""Steps grouped for the interface: the only place that decides which rows the user sees (docs/app.md).

Each CLI declares in its plan which group each step belongs to (`plan` event, `group` field); here a job's steps are
gathered into `StepGroup`, with their own state, bar and error. The import window and the jobs panel show groups;
single steps are left to expand. A step without a group is a group of one step.
"""
from __future__ import annotations

from dataclasses import dataclass

from zapada.app.tasks.jobs import FINISHED_STEP_STATUSES, Job, JobStatus, StepProgress, StepStatus
from zapada.app.tasks.step_labels import DRUMS_STAGE, group_label
from zapada.errors import NO_ERROR, ErrorInfo
from zapada.separation.percussion_tracks import PERCUSSION_STEP
from zapada.separation.stem_curation import DRUM_KIT, PERCUSSION, read_confirmed_drums_kind
from zapada.works.work import WorkPaths

# Internal steps: they are not shown (or expanded), but they count for the state and the failure of their group.
INTERNAL_STEPS = frozenset({"work-file"})
# Steps that download bytes at the same time: their bar is a single one, over the bytes of all of them together.
POOLED_BYTE_STEPS = frozenset({"download-video", "download-audio"})


def settled_status(job: Job, step: StepProgress) -> StepStatus:
    """The state of a step also looking at how its job ended: what never ran does not stay "pending"."""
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
        """The last subject event of its steps (what it separates or which instrument it reads), or empty."""
        return next((step.subject for step in reversed(self.steps) if step.subject), {})

    @property
    def found_step(self) -> StepProgress | None:
        """The step that reports what it found so far (the Mega's `found` subject), or None."""
        return next((step for step in reversed(self.steps) if step.found), None)

    @property
    def drums_kind(self) -> str:
        """What the drums group splits, from the plan its process sent: PERCUSSION if it has the percussion step,
        DRUM_KIT if it has the kit's model step and runs it; empty for any other group, one that did not run its model
        or one without a plan yet."""
        if self.id != DRUMS_STAGE:
            return ""
        ran = {step.id for step, status in zip(self.steps, self.statuses, strict=True) if status != StepStatus.SKIPPED}
        if PERCUSSION_STEP in ran:
            return PERCUSSION
        return DRUM_KIT if DRUMS_STAGE in ran else ""

    @property
    def is_up_to_date(self) -> bool:
        """Every step ended with nothing to redo because its output was current (`skip` marked `up_to_date`): the
        group reads as done, not as skipped."""
        return bool(self.steps) and all(
            status == StepStatus.SKIPPED and step.is_up_to_date for step, status in zip(self.steps, self.statuses,
                                                                                          strict=True))

    @property
    def label(self) -> str:
        return group_label(self.id, self.subject, self.drums_kind)

    @property
    def status(self) -> StepStatus:
        """Failed if a step failed; done if all are done; running if any runs or if it already started and some are
        missing."""
        statuses = set(self.statuses)
        if StepStatus.FAILED in statuses:
            return StepStatus.FAILED
        if statuses <= set(FINISHED_STEP_STATUSES):
            if statuses == {StepStatus.SKIPPED} and not self.is_up_to_date:
                return StepStatus.SKIPPED
            return StepStatus.DONE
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
        """Bytes of the download steps together, or None if none is running or some do not know their total yet."""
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
        """Average weighted by the plan of the steps; the ones that download bytes together weigh by their bytes. None
        if the group has not started (the bar stays empty) or none of its steps knows its total."""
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
        """How long the group took; one that was already up to date, the time its earlier run took (None if unknown)."""
        if self.is_up_to_date:
            earlier = [step.earlier_seconds for step in self.steps if step.earlier_seconds is not None]
            return sum(earlier) if earlier else None
        start = self.started_at
        if start is None:
            return None
        end = self.finished_at
        return (end if end is not None else now) - start

    def remaining_at(self, now: float) -> float | None:
        """The remaining time the running step reports (the largest if several run); None if none reports."""
        values = [value for step in self.running_steps if (value := step.remaining_at(now)) is not None]
        return max(values) if values else None


def job_groups(job: Job) -> list[StepGroup]:
    """The groups of a job's plan, in the order each first appears. A process that failed without marking any step (it
    died between two steps) leaves its error in the first unfinished group."""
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
            position = next(index for index, status in enumerate(target.statuses)
                            if status not in FINISHED_STEP_STATUSES)
            target.statuses[position] = StepStatus.FAILED
            target.failed_step_id, target.error = target.steps[position].id, job.error
    return groups


def job_drums_kind(job: Job) -> str:
    """What the drums job splits, DRUM_KIT or PERCUSSION: from its plan once it sent it, before that from the verdict
    of the work's curation; empty for another step or while the drums are not settled."""
    if job.stage != DRUMS_STAGE:
        return ""
    kind = next((group.drums_kind for group in job_groups(job) if group.id == DRUMS_STAGE), "")
    if kind or job.work_root is None:
        return kind
    return read_confirmed_drums_kind(WorkPaths(job.work_root).curation_file)
