"""The Jobs panel rows with real events and a real click: which of them say "on CPU (slower)" and which "on CPU"."""
import json

import pytest
from job_queue_double import held_queue
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("english")

CASES = [
    pytest.param({"device": "gpu"}, "on GPU", id="gpu-step-on-gpu"),
    pytest.param({"device": "cpu", "fallback": True}, "on CPU (slower)", id="gpu-step-without-gpu-or-forced-or-oom"),
    pytest.param({"device": "cpu"}, "on CPU", id="cpu-by-design-with-a-gpu"),
]


def event_line(**fields) -> str:
    return "@@zapada-progress " + json.dumps(fields) + "\n"


@pytest.fixture
def panel(qtbot, tmp_path):
    job_queue = held_queue()
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    view = JobsPanel(job_queue, PipelineRunner(job_queue, settings))
    qtbot.addWidget(view)
    view.resize(900, 700)
    view.show()
    return view


@pytest.mark.parametrize(("device_fields", "expected"), CASES)
def test_the_rows_of_a_running_step_say_its_processor_and_slower_only_for_a_fallback(
        panel, tmp_path, device_fields, expected):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Nocturne"}))
    panel.set_work(paths.root, "Nocturne")
    job = panel.pipeline_view.runner.run_stage(paths.root, "analyze")
    job.status, job.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(
        job, event_line(event="plan", steps=[{"id": "cqt", "weight": 1}])
        + event_line(event="device", step="cqt", **device_fields) + event_line(event="start", step="cqt")
        + event_line(event="progress", step="cqt", done=40, total=100, unit="seconds"), is_final=False)
    row = panel.pipeline_view.rows["analyze"]
    QTest.mouseClick(row.header_area, Qt.MouseButton.LeftButton, pos=row.header_area.rect().center())
    texts = [row.status.text()] + [group.header.detail.text() for group in row.steps.rows]
    carrying = [text.split("  ·  ") for text in texts if "on " in text]
    assert len(carrying) == 2
    for parts in carrying:
        assert expected in parts
        assert ("(slower)" in " ".join(parts)) is (expected == "on CPU (slower)")
