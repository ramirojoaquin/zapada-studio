"""Rows of "Transcribe the notes" without a screen and with real clicks: one per part with its instrument and engine in
the progress dialog, retry of the failed part, and the group of a part that expands into its steps in the jobs panel.
The events come in through JobQueue._consume with the same protocol the process emits."""
import io
import json

import pytest
from job_queue_double import held_queue
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus, StepStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_progress import TRACK_LEVEL, TRACKS_LEVEL, TaskProgressDialog
from zapada.app.tasks.task_session import TaskSession
from zapada.progress import PlannedStep, ProgressReporter
from zapada.transcription.track_notes import DRUM_HITS
from zapada.transcription.track_transcription import build_plan
from zapada.transcription.tracks_transcription import part_group, part_step
from zapada.works.pipeline import TRACKS_TRANSCRIPTION_STAGE
from zapada.works.work import WorkPaths

PARTS = [("bass", "bass-4-string", "swift-f0", False), ("drums", "drum-kit", "drum-hits", True)]


def events_of(write_file):
    """The text the process would emit: what `write_file` does to a ProgressReporter."""
    output = io.StringIO()
    write_file(ProgressReporter(output))
    return output.getvalue()


def plan_and_subjects(reporter):
    reporter.plan([PlannedStep(part_step(key, step.id), step.weight, part_group(key))
                   for key, _, _, is_drums in PARTS for step in build_plan(DRUM_HITS if is_drums else None)])
    for key, instrument, engine, is_drums in PARTS:
        reporter.subject(part_step(key, build_plan(DRUM_HITS if is_drums else None)[0].id), "instrument",
                         [instrument], engine=engine)


def first_step(key):
    is_drums = dict((part[0], part[3]) for part in PARTS)[key]
    return part_step(key, build_plan(DRUM_HITS if is_drums else None)[0].id)


@pytest.fixture
def job_queue():
    return held_queue()


@pytest.fixture
def app_settings(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


@pytest.fixture
def work_paths(tmp_path):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Zamba", "source_url": "https://example.com/v"}))
    return paths


def enqueue_job(job_queue, work_paths):
    return job_queue.enqueue("Transcribe the notes", [TRACKS_TRANSCRIPTION_STAGE, str(work_paths.root)],
                             work_paths.root,
                             TRACKS_TRANSCRIPTION_STAGE, work_title="Zamba")


def start_job(job_queue, job):
    job.status = JobStatus.RUNNING
    job.started_at = job_queue.clock()


@pytest.fixture
def dialog(qtbot, job_queue, app_settings, work_paths):
    job = enqueue_job(job_queue, work_paths)
    runner = PipelineRunner(job_queue, app_settings)
    session = TaskSession(job_queue, runner, "Transcribe the notes", "Zamba", work_paths.root, [job])
    view = TaskProgressDialog(session)
    qtbot.addWidget(view)
    view.show()
    return view


def test_one_row_per_part_with_instrument_and_engine_and_retry_of_the_failed_one(dialog, job_queue, qtbot):
    job = dialog.session.jobs[0]
    start_job(job_queue, job)
    job_queue._consume(job, events_of(plan_and_subjects), is_final=False)
    # One row for the step, with a row per track indented under it.
    assert [row.level for row in dialog.step_rows] == [TRACKS_LEVEL, TRACK_LEVEL, TRACK_LEVEL]
    assert [row.label.text() for row in dialog.step_rows[1:]] == ["Bass", "Drums"]
    job_queue._consume(job, events_of(lambda reporter: reporter.start(first_step("bass"))), is_final=False)
    _step, bass, _drums = dialog.step_rows
    assert bass.row.status == StepStatus.RUNNING
    # The instrument and the engine of the running track go in its trail of pieces.
    assert bass.trail.text().startswith("4-string bass  ·  SwiftF0")
    job_queue._consume(job, events_of(lambda reporter: reporter.start(first_step("drums"))), is_final=False)
    assert dialog.step_rows[2].trail.text().startswith("Drum kit  ·  drum hits")
    job_queue._consume(job, events_of(lambda reporter: reporter.fail(first_step("drums"), "no hits")), False)
    job_queue._finish(job, JobStatus.FAILED, exit_code=1)
    failed_job = next(row for row in dialog.step_rows if row.label.text() == "Drums")
    assert failed_job.row.status == StepStatus.FAILED
    assert not failed_job.retry_button.isHidden()
    QTest.mouseClick(failed_job.retry_button, Qt.MouseButton.LeftButton)
    [new_job] = dialog.session.jobs
    assert new_job is not job and new_job.stage == TRACKS_TRANSCRIPTION_STAGE
    assert new_job.status == JobStatus.QUEUED


@pytest.fixture
def panel(qtbot, job_queue, app_settings):
    view = JobsPanel(job_queue, PipelineRunner(job_queue, app_settings))
    qtbot.addWidget(view)
    view.resize(900, 900)
    view.show()
    return view


def test_the_group_of_a_part_expands_into_its_steps_in_the_panel(panel, job_queue, work_paths, qtbot):
    job = enqueue_job(job_queue, work_paths)
    start_job(job_queue, job)
    job_queue._consume(job, events_of(plan_and_subjects), is_final=False)
    job_queue._consume(job, events_of(lambda reporter: reporter.start(first_step("bass"))), is_final=False)
    panel.set_work(work_paths.root, "Zamba")
    row = panel.pipeline_view.rows[TRACKS_TRANSCRIPTION_STAGE]
    QTest.mouseClick(row.chevron, Qt.MouseButton.LeftButton)
    assert row.is_expanded
    groups = row.steps.rows
    assert [group.header.label.text() for group in groups] == ["Bass", "Drums"]
    bass = groups[0]
    assert bass.header.detail.text().startswith("4-string bass  ·  SwiftF0")
    assert bass.steps.isHidden()
    qtbot.waitUntil(lambda: bass.expand_button.height() > 0)
    QTest.mouseClick(bass.expand_button, Qt.MouseButton.LeftButton)
    assert not bass.steps.isHidden()
    names = [step.label.text() for step in bass.step_rows]
    assert len(names) == len(build_plan(None)) and all(names)
    assert not any(name.startswith("bass:") for name in names)
