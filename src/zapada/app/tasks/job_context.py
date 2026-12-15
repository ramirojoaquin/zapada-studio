"""What "Report a problem" receives from a step of the Jobs panel that failed or has not answered for a while."""
from __future__ import annotations

from typing import Any

from zapada import problem_report
from zapada.app.tasks.jobs import Job, JobStatus
from zapada.runtime.engines import STAGE_ENGINES

UNKNOWN_PROCESSOR = "unknown"
CPU_PROCESSOR = "cpu"


def processor_of(job: Job) -> str:
    """The processor the step reported (gpu or cpu); if it reported none, cpu when the person forced it."""
    reported = next((step.device for step in reversed(job.steps) if step.device), "")
    if reported:
        return reported
    return CPU_PROCESSOR if job.is_forced_cpu else UNKNOWN_PROCESSOR


def step_of(job: Job) -> str:
    """The step the problem is in: the one that failed, else the one running, else the last of the plan."""
    step = job.failed_step or job.current_step or (job.steps[-1] if job.steps else None)
    return step.id if step is not None else job.stage


def build_job_context(job: Job, now: float) -> dict[str, Any]:
    """The context of `job` for the diagnostics of the report (see `problem_report.build_job_context`)."""
    return problem_report.build_job_context(
        stage=job.stage,
        step=step_of(job),
        engine=STAGE_ENGINES.get(job.stage, "app"),
        processor=processor_of(job),
        status="stalled" if job.status == JobStatus.RUNNING else job.status.value,
        error_code=job.error.code or job.process_error.code,
        exit_code=job.exit_code,
        seconds_without_news=job.seconds_without_news(now),
        log_text=job.log,
    )
