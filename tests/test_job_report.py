"""A step that sends nothing for a while is announced as still working, and the report of a step that failed or stalled
carries its context. Without a screen: the stall rule, the context and its anonymization."""
from pathlib import Path

import pytest

from zapada import problem_report
from zapada.app.tasks import jobs as jobs_module
from zapada.app.tasks.job_context import build_job_context
from zapada.app.tasks.jobs import STALL_THRESHOLD_SECONDS, Job, JobStatus, StepProgress, apply_event
from zapada.app.tasks.pipeline_view import describe_running, describe_stall
from zapada.app.tasks.stall_reasons import is_separating_on_cpu
from zapada.errors import ErrorInfo


def running_job(started: float = 100.0, stage: str = "separate-others") -> Job:
    job = Job(1, "Separate others", [stage, "/work"], Path("/work"), stage, status=JobStatus.RUNNING)
    job.started_at = job.last_news_at = started
    return job


def test_a_job_is_stalled_only_after_the_threshold_without_news():
    job = running_job()
    assert job.seconds_without_news(100.0 + 30) == 30
    assert not job.is_stalled(100.0 + STALL_THRESHOLD_SECONDS - 1)
    assert job.is_stalled(100.0 + STALL_THRESHOLD_SECONDS)


def test_news_restarts_the_count():
    job = running_job()
    job.last_news_at = 100.0 + STALL_THRESHOLD_SECONDS
    assert not job.is_stalled(100.0 + STALL_THRESHOLD_SECONDS + 10)
    assert job.seconds_without_news(100.0 + STALL_THRESHOLD_SECONDS + 10) == 10


@pytest.mark.parametrize("status", [JobStatus.QUEUED, JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED])
def test_only_a_running_job_can_be_stalled(status):
    job = running_job()
    job.status = status
    assert job.seconds_without_news(10_000.0) is None
    assert not job.is_stalled(10_000.0)


def test_a_job_being_cancelled_is_not_reported_as_stalled():
    job = running_job()
    job.is_cancel_requested = True
    assert not job.is_stalled(10_000.0)


def test_a_running_job_that_never_reported_counts_from_its_start():
    job = running_job()
    job.last_news_at = None
    assert job.seconds_without_news(100.0 + 50) == 50


def test_the_status_line_says_how_long_it_has_been_silent():
    job = running_job()
    job.steps = [StepProgress("separate-others")]
    apply_event(job, {"event": "start", "step": "separate-others"}, 100.0)
    assert "Still working" not in describe_running(job, 100.0 + 60)
    assert "Still working, no news for 2:10" in describe_running(job, 100.0 + 130)


def stalled_job(stage: str, device: str = "", is_forced_cpu: bool = False) -> Job:
    job = running_job(stage=stage)
    job.steps = [StepProgress(stage, device=device)]
    job.is_forced_cpu = is_forced_cpu
    return job


@pytest.mark.parametrize(("stage", "device", "is_forced_cpu"), [
    ("separate-stems", "cpu", False), ("separate-vocals", "", True), ("separate-others", "cpu", True)])
def test_a_separation_on_the_processor_says_it_is_slow_and_keeps_going(stage, device, is_forced_cpu):
    job = stalled_job(stage, device, is_forced_cpu)
    assert is_separating_on_cpu(job)
    text = describe_stall(job, 100.0 + 403)
    assert text.startswith("Still working, no news for 6:43.") and "Separating on the processor is slow" in text
    assert "wait or report it" not in text


@pytest.mark.parametrize(("stage", "device"), [("separate-stems", "gpu"), ("separate-stems", ""),
                                               ("transcribe-piano-stem", "cpu"), ("lyrics", "")])
def test_any_other_stall_gets_the_generic_text(stage, device):
    job = stalled_job(stage, device)
    assert not is_separating_on_cpu(job)
    text = describe_stall(job, 100.0 + 403)
    assert text.startswith("Still working, no news for 6:43.") and "wait or report it" in text
    assert "Separating" not in text


def test_a_step_that_is_not_stalled_says_nothing_more():
    assert describe_stall(stalled_job("separate-stems", "cpu"), 100.0 + 10) == ""


def test_any_output_of_the_process_counts_as_news(qapp, tmp_path):
    clock = [0.0]
    queue = jobs_module.JobQueue(clock=lambda: clock[0], has_gpu=lambda: True)
    job = jobs_module.Job(1, "Analyze", ["analyze", str(tmp_path)], tmp_path, "analyze", status=JobStatus.RUNNING)
    job.last_news_at = 0.0
    clock[0] = 90.0
    queue._consume(job, "loading the model\n", False)
    assert job.last_news_at == 90.0
    clock[0] = 100.0
    queue._consume(job, "\n", False)
    assert job.last_news_at == 90.0


def test_the_context_of_a_failed_step_has_its_step_engine_processor_and_log():
    job = running_job()
    job.status = JobStatus.FAILED
    job.exit_code = 1
    job.error = ErrorInfo("separation-low-memory")
    job.steps = [StepProgress("separate-others", device="cpu")]
    job.steps[0].status = jobs_module.StepStatus.FAILED
    job.log = "\n".join(f"line {number}" for number in range(100))
    context = build_job_context(job, 500.0)
    assert context["stage"] == "separate-others"
    assert context["step"] == "separate-others"
    assert context["engine"] == "separation"
    assert context["processor"] == "cpu"
    assert context["status"] == "failed"
    assert context["error_code"] == "separation-low-memory"
    assert context["exit_code"] == 1
    assert context["seconds_without_news"] is None
    assert context["log_tail"].splitlines()[-1] == "line 99"
    assert len(context["log_tail"].splitlines()) == problem_report.JOB_LOG_TAIL_LINES


def test_the_context_of_a_stalled_step_says_for_how_long():
    job = running_job()
    job.is_forced_cpu = True
    context = build_job_context(job, 100.0 + 200)
    assert context["status"] == "stalled"
    assert context["seconds_without_news"] == 200
    assert context["processor"] == "cpu"


def test_the_context_is_anonymous(monkeypatch):
    monkeypatch.setattr(problem_report, "current_user_name", lambda: "marta")
    monkeypatch.setattr(problem_report.Path, "home", lambda: Path("/home/marta"))
    job = running_job()
    job.log = "reading /home/marta/library/Nocturne/audio.wav for marta\n"
    tail = build_job_context(job, 500.0)["log_tail"]
    assert "marta" not in tail
    assert "/home" not in tail
