"""A step that ran out of GPU memory and could not shrink any more leaves the person with a way forward: the row offers
"Run this step on the CPU (slower)" and, for the separation, "Use Fast quality and retry". Real clicks on the buttons;
the queue is the real one with processes that end as the test says."""
from __future__ import annotations

import io
import json

import pytest
from job_queue_double import end_job, idle_queue, job_process
from PySide6.QtCore import QSettings, Qt

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.pipeline_view import PipelineView
from zapada.errors import EXIT_GPU_MEMORY, GPU_OUT_OF_MEMORY, ErrorInfo
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime import engine_options
from zapada.works.stages import SEPARATE_DRUMS_STAGE, SEPARATE_VOCALS_STAGE
from zapada.works.work import WorkPaths

RAW_TORCH_TEXT = "CUDA out of memory. Tried to allocate 566.00 MiB"


@pytest.fixture
def paths(tmp_path):
    work = WorkPaths(tmp_path / "work")
    work.work_file.parent.mkdir(parents=True)
    work.work_file.write_text(json.dumps({"title": "Sample song"}), encoding="utf-8")
    work.audio_file.write_bytes(b"audio")
    return work


@pytest.fixture
def settings(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


def fail_out_of_memory(queue, job) -> None:
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.plan([PlannedStep(job.stage)])
    reporter.start(job.stage)
    reporter.fail(job.stage, ErrorInfo(GPU_OUT_OF_MEMORY, detail=RAW_TORCH_TEXT))
    job_process(queue, job).print_text(stream.getvalue())
    end_job(queue, job, EXIT_GPU_MEMORY)


def open_view(qtbot, queue, settings, paths) -> tuple[PipelineView, list]:
    runner = PipelineRunner(queue, settings)
    view = PipelineView(queue, runner, lambda: 0.0)
    qtbot.addWidget(view)
    requests: list = []
    view.task_requested.connect(requests.append)
    view.set_work(paths.root, "Sample song")
    view.show()
    return view, requests


def failed_drums_job(qtbot, queue, paths):
    job = queue.enqueue("Drums", [SEPARATE_DRUMS_STAGE, str(paths.root)], paths.root, SEPARATE_DRUMS_STAGE)
    qtbot.waitUntil(lambda: job.status == JobStatus.RUNNING)
    fail_out_of_memory(queue, job)
    qtbot.waitUntil(lambda: job.status == JobStatus.FAILED)
    return job


def test_a_step_out_of_memory_offers_the_cpu_and_the_fast_quality_and_the_cpu_button_runs_it_on_the_processor(
        qtbot, paths, settings):
    settings.separation_quality = engine_options.MAXIMUM
    queue = idle_queue()
    view, requests = open_view(qtbot, queue, settings, paths)
    failed_drums_job(qtbot, queue, paths)
    view.refresh()
    row = view.rows[SEPARATE_DRUMS_STAGE]
    assert row.cpu_button.isVisible() and row.fast_button.isVisible()
    assert row.cpu_button.text() == "Run this step on the CPU (slower)"
    assert row.fast_button.text() == "Use Fast quality and retry"
    qtbot.mouseClick(row.cpu_button, Qt.MouseButton.LeftButton)
    assert len(requests) == 1
    job = requests[0].enqueue()[0]
    assert job.stage == SEPARATE_DRUMS_STAGE and job.is_forced_cpu
    assert settings.separation_quality != engine_options.FAST


def test_the_fast_quality_button_sets_the_quality_and_retries_the_step(qtbot, paths, settings):
    settings.separation_quality = engine_options.MAXIMUM
    queue = idle_queue()
    view, requests = open_view(qtbot, queue, settings, paths)
    failed_drums_job(qtbot, queue, paths)
    view.refresh()
    row = view.rows[SEPARATE_DRUMS_STAGE]
    qtbot.mouseClick(row.fast_button, Qt.MouseButton.LeftButton)
    assert settings.separation_quality == engine_options.FAST
    assert len(requests) == 1
    job = requests[0].enqueue()[0]
    assert job.stage == SEPARATE_DRUMS_STAGE and not job.is_forced_cpu


def test_with_the_fast_quality_already_set_only_the_cpu_is_offered(qtbot, paths, settings):
    settings.separation_quality = engine_options.FAST
    queue = idle_queue()
    view, _ = open_view(qtbot, queue, settings, paths)
    failed_drums_job(qtbot, queue, paths)
    view.refresh()
    row = view.rows[SEPARATE_DRUMS_STAGE]
    assert row.cpu_button.isVisible() and not row.fast_button.isVisible()


def test_a_step_that_failed_for_another_reason_or_did_not_fail_offers_neither(qtbot, paths, settings):
    queue = idle_queue()
    view, _ = open_view(qtbot, queue, settings, paths)
    view.refresh()
    row = view.rows[SEPARATE_VOCALS_STAGE]
    assert not row.cpu_button.isVisible() and not row.fast_button.isVisible()
    job = queue.enqueue("Vocals", [SEPARATE_VOCALS_STAGE, str(paths.root)], paths.root, SEPARATE_VOCALS_STAGE)
    qtbot.waitUntil(lambda: job.status == JobStatus.RUNNING)
    end_job(queue, job, 1)
    qtbot.waitUntil(lambda: job.status == JobStatus.FAILED)
    view.refresh()
    assert not row.cpu_button.isVisible() and not row.fast_button.isVisible()
