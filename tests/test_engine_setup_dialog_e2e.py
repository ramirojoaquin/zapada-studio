"""The first start window with real clicks and a simulated download (the job's progress is fed to the queue, nothing
goes to the network): the card and the sizes, the progress, "Later", "Hide", the fall back to the processor, the
error with "Try again" and the lack of disk space."""
from __future__ import annotations

import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from zapada.app.dialogs import engine_setup_dialog
from zapada.app.dialogs.engine_setup_dialog import EngineSetupDialog, format_size
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.progress import PREFIX

GB = 1_000_000_000
NVIDIA_PLAN = {"variant": "cuda", "backend": "cuda", "gpu_name": "NVIDIA GeForce RTX 3070", "driver": "620.73",
               "gfx": "", "fallback_reason": "", "download_bytes": int(4.7 * GB), "installed_bytes": int(7.2 * GB),
               "free_bytes": 200 * GB, "has_space": True}


@pytest.fixture
def queue(monkeypatch):
    job_queue = JobQueue()
    monkeypatch.setattr(job_queue, "_schedule", lambda: None)
    return job_queue


def open_dialog(qtbot, queue, plan=NVIDIA_PLAN, state=None) -> EngineSetupDialog:
    dialog = EngineSetupDialog(queue, plan_reader=lambda: dict(plan), state_reader=lambda: state)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.plan is not None, timeout=5000)
    return dialog


def feed(queue, job, *events: dict) -> None:
    queue._consume(job, "".join(PREFIX + json.dumps(event) + "\n" for event in events), is_final=False)


def run_download(queue, job, fraction: float) -> None:
    job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    steps = [{"id": "download-engine", "weight": 0.5}, {"id": "install-engine", "weight": 0.5}]
    feed(queue, job, {"event": "plan", "steps": steps}, {"event": "start", "step": "download-engine"},
         {"event": "progress", "step": "download-engine", "done": fraction * 100, "total": 100, "unit": "bytes",
          "rate": None, "remaining": None})


def test_the_window_says_the_card_and_the_sizes_and_starts_on_its_own(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    assert "NVIDIA GeForce RTX 3070" in dialog.message.text()
    assert format_size(int(4.7 * GB)) in dialog.message.text() and format_size(int(7.2 * GB)) in dialog.message.text()
    assert dialog.job is not None and dialog.job.arguments == ["install-engines", "--variant", "cuda"]
    run_download(queue, dialog.job, 0.5)
    assert dialog.progress.value() == pytest.approx(250, abs=2)


def test_later_stops_the_download_and_closes(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    job = dialog.job
    QTest.mouseClick(dialog.later_button, Qt.MouseButton.LeftButton)
    assert job.status == JobStatus.CANCELLED
    assert not dialog.isVisible()


def test_hide_keeps_the_download_going_in_the_jobs_panel(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    QTest.mouseClick(dialog.hide_button, Qt.MouseButton.LeftButton)
    assert not dialog.isVisible() and dialog.job.is_active


def test_the_end_of_the_download_says_it_is_ready(qtbot, queue, monkeypatch):
    activated = []
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: activated.append(True))
    dialog = open_dialog(qtbot, queue, state={"variant": "cuda", "backend": "cuda", "fallback_reason": ""})
    run_download(queue, dialog.job, 1.0)
    queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    assert dialog.message.text() == "The AI engine is ready."
    assert dialog.progress.value() == dialog.progress.maximum() and activated == [True]
    assert dialog.close_button.isVisible() and not dialog.later_button.isVisible() and dialog.notice.isHidden()
    QTest.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
    assert not dialog.isVisible()


def test_a_card_that_does_not_answer_ends_on_the_processor_with_a_notice(qtbot, queue, monkeypatch):
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: None)
    state = {"variant": "cpu", "backend": "cpu", "gpu_name": "NVIDIA GeForce RTX 3070",
             "fallback_reason": "check-failed"}
    dialog = open_dialog(qtbot, queue, state=state)
    queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    assert "NVIDIA GeForce RTX 3070" in dialog.notice.text() and "processor" in dialog.notice.text()
    assert dialog.notice.isVisible()


def test_an_old_driver_is_announced_before_downloading_the_processor_engine(qtbot, queue):
    plan = {**NVIDIA_PLAN, "variant": "cpu", "backend": "cpu", "fallback_reason": "old-driver"}
    dialog = open_dialog(qtbot, queue, plan)
    assert "processor" in dialog.message.text() and "driver is too old" in dialog.notice.text()
    assert dialog.job.arguments[-1] == "cpu"


def test_a_failed_download_shows_the_error_and_try_again_queues_it_again(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    first = dialog.job
    run_download(queue, first, 0.2)
    feed(queue, first, {"event": "fail", "step": "download-engine", "error": {
        "code": "model-download", "params": {"name": "torch.whl", "url": "https://x"}, "detail": "timeout"}})
    first.error = first.failed_step.error
    queue._finish(first, JobStatus.FAILED, exit_code=1)
    assert "torch.whl" in dialog.message.text()
    assert dialog.retry_button.isVisible()
    QTest.mouseClick(dialog.retry_button, Qt.MouseButton.LeftButton)
    assert dialog.job is not first and dialog.job.status == JobStatus.QUEUED
    assert dialog.later_button.isVisible() and not dialog.retry_button.isVisible()


def test_without_disk_space_it_does_not_start(qtbot, queue):
    plan = {**NVIDIA_PLAN, "free_bytes": 2 * GB, "has_space": False}
    dialog = open_dialog(qtbot, queue, plan)
    assert dialog.job is None and not queue.jobs
    assert format_size(2 * GB) in dialog.notice.text()
    assert dialog.close_button.isVisible() and not dialog.later_button.isVisible()
