"""A step that ran out of memory and that the queue could not run any lighter way (it already waited for memory, retried
and moved to the CPU) leaves the person with a way forward: for the separation the row offers "Use Fast quality and
retry", and "Run this step on the CPU (slower)" no longer, because it already ran there. Real clicks on the buttons; the
queue is the real one with processes that end as the test says, on a simulated machine with plenty of free memory."""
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
from zapada.errors import EXIT_OUT_OF_MEMORY, GPU_OUT_OF_MEMORY, RAM_OUT_OF_MEMORY, ErrorInfo
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime import engine_options, resource_budget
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


def fail_out_of_memory(queue, job, code: str = GPU_OUT_OF_MEMORY) -> None:
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.plan([PlannedStep(job.stage)])
    reporter.start(job.stage)
    reporter.fail(job.stage, ErrorInfo(code, detail=RAW_TORCH_TEXT))
    job_process(queue, job).print_text(stream.getvalue())
    end_job(queue, job, EXIT_OUT_OF_MEMORY)


def roomy_queue():
    return idle_queue(read_machine=lambda: resource_budget.Machine(24000, 32000, 12))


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
    """The drums run out of GPU memory, wait and run out again, move to the CPU and run out of RAM there."""
    job = queue.enqueue("Drums", [SEPARATE_DRUMS_STAGE, str(paths.root)], paths.root, SEPARATE_DRUMS_STAGE)
    for attempt, code in enumerate((GPU_OUT_OF_MEMORY, GPU_OUT_OF_MEMORY, RAM_OUT_OF_MEMORY), start=1):
        qtbot.waitUntil(lambda: job.status == JobStatus.RUNNING and job.memory_failures == attempt - 1)
        fail_out_of_memory(queue, job, code)
    qtbot.waitUntil(lambda: job.status == JobStatus.FAILED)
    assert job.is_forced_cpu and job.error.code == RAM_OUT_OF_MEMORY
    return job


def test_a_step_out_of_memory_also_on_the_cpu_offers_the_fast_quality_and_not_the_cpu_again(qtbot, paths, settings):
    settings.separation_quality = engine_options.MAXIMUM
    queue = roomy_queue()
    view, _ = open_view(qtbot, queue, settings, paths)
    failed_drums_job(qtbot, queue, paths)
    view.refresh()
    row = view.rows[SEPARATE_DRUMS_STAGE]
    assert row.fast_button.isVisible() and not row.cpu_button.isVisible()
    assert row.fast_button.text() == "Use Fast quality and retry"


def test_the_fast_quality_button_sets_the_quality_and_retries_the_step(qtbot, paths, settings):
    settings.separation_quality = engine_options.MAXIMUM
    queue = roomy_queue()
    view, requests = open_view(qtbot, queue, settings, paths)
    failed_drums_job(qtbot, queue, paths)
    view.refresh()
    row = view.rows[SEPARATE_DRUMS_STAGE]
    qtbot.mouseClick(row.fast_button, Qt.MouseButton.LeftButton)
    assert settings.separation_quality == engine_options.FAST
    assert len(requests) == 1
    job = requests[0].enqueue()[0]
    assert job.stage == SEPARATE_DRUMS_STAGE and not job.is_forced_cpu


def test_with_the_fast_quality_already_set_neither_is_offered_after_the_cpu_also_ran_out(qtbot, paths, settings):
    settings.separation_quality = engine_options.FAST
    queue = roomy_queue()
    view, _ = open_view(qtbot, queue, settings, paths)
    failed_drums_job(qtbot, queue, paths)
    view.refresh()
    row = view.rows[SEPARATE_DRUMS_STAGE]
    assert not row.cpu_button.isVisible() and not row.fast_button.isVisible()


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
