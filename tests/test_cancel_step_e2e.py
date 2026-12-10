"""Cancelling a running step from the jobs panel with real clicks: the step says it is cancelling and its button stays
disabled until the process really ends; then the row shows the step as not run and can run it again."""
import json

import pytest
from job_queue_double import StubbornProcess, idle_queue, job_process
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.works.work import WorkPaths


@pytest.fixture
def work(tmp_path):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Zamba"}))
    return paths


def test_cancelling_a_running_step_waits_for_its_process(qtbot, tmp_path, work):
    queue = idle_queue(create_process=StubbornProcess)
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    panel = JobsPanel(queue, PipelineRunner(queue, settings))
    qtbot.addWidget(panel)
    panel.resize(700, 900)
    panel.show()
    panel.set_work(work.root, "Zamba")
    job = queue.enqueue("Analyze", ["analyze", str(work.root)], work.root, "analyze")
    row = panel.pipeline_view.rows["analyze"]
    assert job.status == JobStatus.RUNNING and row.action.isEnabled() and row.action.text() == "Cancel"
    QTest.mouseClick(row.action, Qt.MouseButton.LeftButton)
    assert job.is_cancel_requested and job.status == JobStatus.RUNNING
    assert row.status.text().startswith("Cancelling...")
    assert not row.action.isEnabled()
    job_process(queue, job).kill()
    assert job.status == JobStatus.CANCELLED
    assert row.action.isEnabled() and row.action.text() == "Run"
