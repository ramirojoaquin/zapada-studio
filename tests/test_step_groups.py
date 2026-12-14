"""Grouped steps: the state, bar and error of each group come from its steps, and the internal step is hidden."""
import json

import pytest

from zapada.app.tasks.jobs import JobQueue, JobStatus, StepStatus
from zapada.app.tasks.step_groups import job_groups
from zapada.errors import ErrorInfo


def event_line(**fields):
    return "@@zapada-progress " + json.dumps(fields) + "\n"


PLAN = event_line(event="plan", steps=[
    {"id": "metadata", "weight": 1, "group": "download"},
    {"id": "download-video", "weight": 4, "group": "download"},
    {"id": "download-audio", "weight": 2, "group": "download"},
    {"id": "proxy", "weight": 3, "group": "prepare-video"},
    {"id": "work-file", "weight": 1, "group": "prepare-video"},
])


@pytest.fixture
def job_queue(monkeypatch):
    job_queue = JobQueue()
    monkeypatch.setattr(job_queue, "_schedule", lambda: None)
    return job_queue


@pytest.fixture
def job(job_queue, tmp_path):
    job = job_queue.enqueue("Import", ["fetch"], tmp_path, "fetch")
    job.status = JobStatus.RUNNING
    job.started_at = job_queue.clock()
    job_queue._consume(job, PLAN, is_final=False)
    return job


def feed(job_queue, job, *events_of):
    job_queue._consume(job, "".join(events_of), is_final=False)


def test_the_steps_are_gathered_by_group_in_order(job):
    groups = job_groups(job)
    assert [group.id for group in groups] == ["download", "prepare-video"]
    assert [step.id for step in groups[0].steps] == ["metadata", "download-video", "download-audio"]


def test_the_internal_step_is_hidden_but_counts_for_the_group(job_queue, job):
    group = job_groups(job)[1]
    assert [step.id for step in group.visible_steps] == ["proxy"]
    feed(job_queue, job, event_line(event="start", step="proxy"), event_line(event="done", step="proxy"))
    assert job_groups(job)[1].status == StepStatus.RUNNING
    feed(job_queue, job, event_line(event="start", step="work-file"), event_line(event="done", step="work-file"))
    assert job_groups(job)[1].status == StepStatus.DONE


def test_two_groups_run_at_the_same_time(job_queue, job):
    feed(job_queue, job, event_line(event="start", step="download-video"), event_line(event="start", step="proxy"))
    assert [group.status for group in job_groups(job)] == [StepStatus.RUNNING, StepStatus.RUNNING]


def test_the_download_bar_adds_the_bytes_of_both_streams(job_queue, job):
    feed(job_queue, job,
              event_line(event="start", step="download-video"), event_line(event="start", step="download-audio"),
              event_line(event="progress", step="download-video", done=100, total=300, unit="bytes", rate=10),
              event_line(event="progress", step="download-audio", done=100, total=100, unit="bytes", rate=5))
    pooled = job_groups(job)[0].pooled_bytes()
    assert (pooled.done, pooled.total, pooled.rate) == (200, 400, 15)


def test_without_a_known_total_the_bar_is_indeterminate(job_queue, job):
    feed(job_queue, job, event_line(event="start", step="metadata"))
    group = job_groups(job)[0]
    assert group.status == StepStatus.RUNNING
    assert group.fraction is None


def test_a_failing_step_leaves_the_error_on_the_group_row(job_queue, job):
    feed(job_queue, job, event_line(event="start", step="download-audio"),
              event_line(event="fail", step="download-audio", error="no network"))
    job_queue._finish(job, JobStatus.FAILED, exit_code=1)
    group = job_groups(job)[0]
    assert group.status == StepStatus.FAILED
    assert (group.failed_step_id, group.error) == ("download-audio", ErrorInfo(detail="no network"))
    assert job_groups(job)[1].status == StepStatus.CANCELLED


def test_a_finished_group_marks_100_percent(job_queue, job):
    for step in ("metadata", "download-video", "download-audio"):
        feed(job_queue, job, event_line(event="start", step=step), event_line(event="done", step=step))
    group = job_groups(job)[0]
    assert group.status == StepStatus.DONE and group.fraction == 1.0


def test_a_step_without_a_group_is_a_group_of_one_step(job_queue, tmp_path):
    job = job_queue.enqueue("Steps", ["x"], tmp_path, "fetch")
    job_queue._consume(job, event_line(event="plan", steps=[{"id": "a", "weight": 1}, {"id": "b", "weight": 1}]),
                  is_final=False)
    assert [group.id for group in job_groups(job)] == ["a", "b"]
