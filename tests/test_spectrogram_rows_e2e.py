"""The row of "Spectrogram of the separated tracks" in the progress dialog: it is one run that fills in track by track
and reads as unfinished while a separation that adds tracks is pending, however the batch before it ended. The events
come in through JobQueue._consume with the protocol the process emits."""
import json

import pytest
from job_queue_double import held_queue
from PySide6.QtCore import QSettings
from test_tracks_rows_e2e import events_of

from zapada.app.settings import AppSettings
from zapada.app.tasks import task_session
from zapada.app.tasks.jobs import JobStatus, StepStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.app.tasks.task_session import TaskSession
from zapada.audio import analyze_tracks
from zapada.works.pipeline import SEPARATE_DRUMS_STAGE, SEPARATE_VOCALS_STAGE, TRACKS_ANALYSIS_STAGE
from zapada.works.work import WorkPaths

LABEL = "Spectrogram of the separated tracks"


@pytest.fixture
def job_queue():
    return held_queue()


@pytest.fixture
def dialog(qtbot, job_queue, tmp_path):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Song"}))
    job = job_queue.enqueue(LABEL, [TRACKS_ANALYSIS_STAGE, str(paths.root)], paths.root, TRACKS_ANALYSIS_STAGE,
                            work_title="Song")
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    session = TaskSession(job_queue, PipelineRunner(job_queue, settings), "Import", "Song", paths.root, [job])
    view = TaskProgressDialog(session)
    qtbot.addWidget(view)
    view.show()
    return view


def pending(monkeypatch, stages: set[str], ready: int, total: int) -> None:
    """The work has `ready` of its `total - len(stages)` tracks with a spectrogram; `stages` still wait to run."""
    files = {f"track-{index}": None for index in range(total - len(stages))}
    monkeypatch.setattr(task_session, "pending_separation_stages", lambda paths: set(stages))
    monkeypatch.setattr(task_session, "track_audio_files", lambda paths: files)
    monkeypatch.setattr(task_session, "pending_tracks", lambda paths: list(files)[ready:])
    waiting = [type("Parts", (), {"part": stage})() for stage in stages]
    monkeypatch.setattr(task_session, "select_jobs_or_none", lambda paths: waiting)
    monkeypatch.setattr(task_session, "part_separation_stage", lambda part: part)


def run_batch(job_queue, job) -> None:
    job.status = JobStatus.RUNNING

    def report(reporter) -> None:
        reporter.plan(analyze_tracks.PLAN)
        reporter.start(analyze_tracks.STEP)
        reporter.done(analyze_tracks.STEP)

    job_queue._consume(job, events_of(report), is_final=False)
    job_queue._finish(job, JobStatus.DONE, exit_code=0)


def spectrogram_row(dialog):
    return next(row for row in dialog.step_rows if row.label.text() == LABEL)


def test_the_row_runs_and_says_what_it_waits_for_until_the_last_separation_ends(dialog, job_queue, monkeypatch):
    job = dialog.session.jobs[0]
    dialog.session.pending_stages = [SEPARATE_VOCALS_STAGE, SEPARATE_DRUMS_STAGE]
    pending(monkeypatch, {SEPARATE_VOCALS_STAGE, SEPARATE_DRUMS_STAGE}, ready=6, total=14)
    run_batch(job_queue, job)
    row = spectrogram_row(dialog)
    # The batch ended with 6 tracks, but two separations will add more: the step is not finished.
    assert row.row.status == StepStatus.RUNNING
    assert row.detail.text() == "6 of 14 tracks  ·  Waiting for Fine separation: vocals, Fine separation: drums"
    assert dialog.counter_label.text().startswith("0 of 3 steps")

    dialog.session.pending_stages = [SEPARATE_VOCALS_STAGE]
    pending(monkeypatch, {SEPARATE_VOCALS_STAGE}, ready=12, total=14)
    dialog.refresh()
    assert spectrogram_row(dialog).detail.text() == "12 of 14 tracks  ·  Waiting for Fine separation: vocals"

    dialog.session.pending_stages = []
    pending(monkeypatch, set(), ready=14, total=14)
    dialog.refresh()
    assert spectrogram_row(dialog).row.status == StepStatus.DONE
    assert "Waiting" not in spectrogram_row(dialog).detail.text()


def test_the_row_is_done_when_no_separation_is_pending(dialog, job_queue, monkeypatch):
    pending(monkeypatch, set(), ready=6, total=6)
    run_batch(job_queue, dialog.session.jobs[0])
    assert spectrogram_row(dialog).row.status == StepStatus.DONE
