"""Progress dialog of an import without processes: the plan events come in through JobQueue._consume, the rows appear in
order, each state shows and the pipeline is queued only when the fetch ends."""
import json

import pytest
from job_queue_double import held_queue
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QMessageBox

from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.tasks.import_session import ImportSession, NewWorkRequest
from zapada.app.tasks.jobs import JobStatus, StepStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_coordinator import TaskCoordinator
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.errors import ErrorInfo
from zapada.works.modes import MODE_PIANO_SOLO
from zapada.works.work import WorkPaths

PLAN = ["metadata", "download-video", "merge"]
SEPARATION_ROWS = ["Separate instruments", "Sort the separated tracks", "Separate the lead and backing vocals",
                   "Separate the drum kit", "Separate the other instruments"]
SEPARATION_JOBS = ["separate-stems", "curate-stems"]


def event_line(**fields):
    return "@@zapada-progress " + json.dumps(fields) + "\n"


def plan(*steps):
    return event_line(event="plan", steps=[{"id": step, "weight": 1} for step in steps])


@pytest.fixture
def app_settings(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))


@pytest.fixture
def job_queue():
    return held_queue()


@pytest.fixture
def work_paths(tmp_path):
    paths = WorkPaths(tmp_path / "obra")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Nocturno"}))
    return paths


def start_job(job_queue, job):
    job.status = JobStatus.RUNNING
    job.started_at = job_queue.clock()


def finish_job(job_queue, job, status=JobStatus.DONE):
    job_queue._finish(job, status, exit_code=0 if status == JobStatus.DONE else 1)


@pytest.fixture
def import_dialog(qtbot, job_queue, app_settings, work_paths):
    runner = PipelineRunner(job_queue, app_settings)
    job = job_queue.enqueue("Import: Nocturno", ["fetch", "https://example.com/v", str(work_paths.root)],
                           work_paths.root, "fetch", work_title="Nocturno")
    request = NewWorkRequest("https://example.com/v", "Nocturno", False, mode=MODE_PIANO_SOLO)
    session = ImportSession(job_queue, runner, request, "Nocturno", work_paths.root, job)
    dialog = TaskProgressDialog(session)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def row_texts(dialog):
    return [row.label.text() for row in dialog.step_rows]


def badges(dialog):
    return [row.badge.text() for row in dialog.step_rows]


def test_the_rows_follow_the_plan_events_and_not_a_fixed_list(import_dialog, job_queue):
    session = import_dialog.session
    assert row_texts(import_dialog)[0] == "Import"
    start_job(job_queue, session.fetch_job)
    job_queue._consume(session.fetch_job, plan("metadata", "otro-paso-nuevo", "merge"), is_final=False)
    assert row_texts(import_dialog)[:3] == ["Read the video information", "otro-paso-nuevo", "Merge video and audio"]
    # Piano solo transcribes the mix and is separated too (every mode separates): its separation follows.
    assert row_texts(import_dialog)[3:] == ["Transcribe audio", "Analyze spectrogram", "Generate score",
                                            *SEPARATION_ROWS]
    assert badges(import_dialog) == ["Pending"] * 11


def test_states_of_each_step_in_order(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, plan(*PLAN), is_final=False)
    job_queue._consume(job, event_line(event="start", step="metadata") + event_line(event="done", step="metadata")
                  + event_line(event="start", step="download-video")
                  + event_line(event="progress", step="download-video", done=25, total=100, unit="bytes"), False)
    assert badges(import_dialog)[:3] == ["OK", "25%", "Pending"]
    assert import_dialog.step_rows[0].row.status == StepStatus.DONE
    assert import_dialog.step_rows[1].row.status == StepStatus.RUNNING
    assert import_dialog.step_rows[1].detail.text() != ""
    assert import_dialog.background_button.isVisible()
    assert not import_dialog.close_button.isVisible()


def test_a_step_without_a_total_is_indeterminate(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, plan(*PLAN) + event_line(event="start", step="metadata"), is_final=False)
    assert badges(import_dialog)[0] == "Running"
    assert import_dialog.step_rows[0].track.target is None


def test_failure_shows_the_error_and_retry_queues_again(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, plan(*PLAN) + event_line(event="start", step="metadata")
                  + event_line(event="fail", step="metadata", error="sin red"), is_final=False)
    finish_job(job_queue, job, JobStatus.FAILED)
    row = import_dialog.step_rows[0]
    assert badges(import_dialog)[0] == "Failed"
    assert row.error.text() == "sin red"
    assert not row.error.isHidden()
    assert not row.retry_button.isHidden()
    assert import_dialog.retry_button.isVisible()
    assert not import_dialog.final_button.isEnabled()
    assert badges(import_dialog)[-2:] == ["Not run", "Not run"]
    assert "failed" in import_dialog.status_label.text().lower()
    row.retry_button.click()
    new_job = import_dialog.session.fetch_job
    assert new_job is not job and new_job.status == JobStatus.QUEUED
    assert new_job.arguments == job.arguments
    assert import_dialog.session.jobs == [new_job]
    assert badges(import_dialog) == ["Pending"] * len(import_dialog.step_rows)


def test_fetch_failure_with_parallel_steps_each_red_row_carries_its_error(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, event_line(event="plan", steps=[
        {"id": "download-video", "weight": 1, "group": "download"},
        {"id": "download-audio", "weight": 1, "group": "download"},
        {"id": "merge", "weight": 1, "group": "prepare"}]), is_final=False)
    job_queue._consume(job, event_line(event="start", step="download-video")
                       + event_line(event="start", step="download-audio")
                       + event_line(event="fail", step="download-audio", error="HTTP 404"), is_final=False)
    job.error = ErrorInfo(detail="HTTP 404")
    finish_job(job_queue, job, JobStatus.FAILED)
    rows = import_dialog.session.rows()
    rojas = [row for row in rows if row.status == StepStatus.FAILED]
    assert rojas and all(row.error for row in rojas)
    assert [row.error for row in rojas] == [ErrorInfo(detail="HTTP 404")]
    assert [row.status for row in rows[1:]] == [StepStatus.CANCELLED] * (len(rows) - 1)
    assert not import_dialog.step_rows[0].error.isHidden()


def test_retrying_a_pipeline_step_requeues_only_it_and_what_depended_on_it(import_dialog, job_queue, work_paths):
    session = import_dialog.session
    finish_job(job_queue, session.fetch_job)
    session.start_pipeline(work_paths.root)
    audio, analysis, _score, *_separation = session.jobs[1:]
    finish_job(job_queue, audio, JobStatus.FAILED)
    import_dialog.retry_failed()
    assert [job.stage for job in session.jobs[1:]] == ["transcribe-audio", "score", "analyze", *SEPARATION_JOBS]
    assert audio not in session.jobs and session.jobs[3] is analysis
    assert session.jobs[1].status == JobStatus.QUEUED
    assert session.failed_row() is None


def test_open_work_is_enabled_at_the_end_and_emits_the_path(import_dialog, job_queue, work_paths, qtbot):
    session = import_dialog.session
    finish_job(job_queue, session.fetch_job)
    session.start_pipeline(work_paths.root)
    assert import_dialog.final_button.isEnabled()
    assert import_dialog.final_button.text() == "Open work"
    assert not import_dialog.final_button.property("variant")
    for job in session.jobs[1:]:
        finish_job(job_queue, job)
    assert not import_dialog.background_button.isVisible()
    assert import_dialog.close_button.isVisible()
    assert import_dialog.final_button.property("variant") == "primary"
    assert import_dialog.status_label.text().startswith("Ready")
    opened = []
    session.on_finish = lambda: opened.append(session.root)
    import_dialog.final_button.click()
    assert opened == [work_paths.root]
    assert not import_dialog.isVisible()


def test_run_in_background_closes_the_dialog_and_the_jobs_go_on(import_dialog, job_queue):
    session = import_dialog.session
    start_job(job_queue, session.fetch_job)
    import_dialog.background_button.click()
    assert not import_dialog.isVisible()
    assert session.fetch_job.status == JobStatus.RUNNING
    assert session.is_active
    job_queue._consume(session.fetch_job, plan(*PLAN), is_final=False)
    import_dialog.show()
    assert len(import_dialog.step_rows) == len(PLAN) + 3 + len(SEPARATION_ROWS)


def test_the_dialog_can_be_reopened_and_shows_the_progress_made(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, plan(*PLAN) + event_line(event="start", step="metadata")
                  + event_line(event="done", step="metadata"), is_final=False)
    import_dialog.close()
    import_dialog.show()
    assert badges(import_dialog)[0] == "OK"
    assert import_dialog.summary.text().startswith("Nocturno  ·  1 of 11 steps")


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch, work_paths):
    app_settings = AppSettings(QSettings(str(tmp_path / "ventana.ini"), QSettings.Format.IniFormat))
    window = MainWindow(app_settings)
    qtbot.addWidget(window)
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    monkeypatch.setattr(TaskCoordinator, "_target_folder", staticmethod(lambda request: work_paths.root))
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments, **options: QMessageBox.StandardButton.Yes)
    return window


def import_and_finish_the_fetch(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    assert session.pending_stages
    assert window.tasks.dialogs[session].isVisible()
    finish_job(window.queue, session.fetch_job)
    return session


def test_the_pipeline_is_queued_only_when_the_fetch_ends(window):
    session = import_and_finish_the_fetch(window)
    assert [job.stage for job in session.jobs] == ["fetch", "transcribe-audio", "analyze", "score", *SEPARATION_JOBS]
    group = window.queue.group_of(session.jobs[1])
    assert group is not None and group.label == "Import work"
    assert session.pending_stages == []


def test_if_the_fetch_fails_the_pipeline_is_not_queued(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    finish_job(window.queue, session.fetch_job, JobStatus.FAILED)
    assert [job.stage for job in session.jobs] == ["fetch"]
    assert session.is_blocked and not session.is_active


def test_reopening_the_dialog_from_the_library_card(window, work_paths):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    dialog = window.tasks.dialogs[session]
    dialog.close()
    assert not dialog.isVisible()
    window.library_view.import_requested.emit(work_paths.root)
    assert dialog.isVisible()


def test_the_jobs_panel_button_reopens_the_dialog(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    dialog = window.tasks.dialogs[session]
    dialog.close()
    window.jobs_panel.set_work(session.root, "Nocturno")
    button = window.jobs_panel.pipeline_view.progress_button
    assert not button.isHidden()
    button.click()
    assert dialog.isVisible()


def announce_audio(window, job):
    window.queue.job_milestone.emit(job, "audio")


def test_with_the_audio_ready_only_the_steps_that_need_it_start(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    start_job(window.queue, session.fetch_job)
    announce_audio(window, session.fetch_job)
    assert [job.stage for job in session.jobs] == ["fetch", "transcribe-audio", "analyze", *SEPARATION_JOBS]
    assert session.pending_stages == ["score"]
    finish_job(window.queue, session.fetch_job)
    assert [job.stage for job in session.jobs] == ["fetch", "transcribe-audio", "analyze", *SEPARATION_JOBS, "score"]


def test_another_milestone_or_a_repeated_notice_does_not_queue_more(window):
    request = NewWorkRequest("https://example.com/v", "Nocturno", True, False, mode=MODE_PIANO_SOLO)
    session = window.tasks.start_import(request)
    window.queue.job_milestone.emit(session.fetch_job, "otro")
    assert len(session.jobs) == 1
    announce_audio(window, session.fetch_job)
    announce_audio(window, session.fetch_job)
    assert [job.stage for job in session.jobs] == ["fetch", "transcribe-audio", "analyze", *SEPARATION_JOBS]


def test_the_unnamed_project_is_created_when_no_import_job_is_left(window, monkeypatch, work_paths):
    target = work_paths.root.parent / "proyecto"
    moved = []
    monkeypatch.setattr(TaskCoordinator, "_promote_to_project", lambda self, source: moved.append(source) or target)
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "", False, False, mode=MODE_PIANO_SOLO))
    assert session.is_promotion_pending
    start_job(window.queue, session.fetch_job)
    announce_audio(window, session.fetch_job)
    finish_job(window.queue, session.fetch_job)
    assert moved == [] and not session.can_finish

    def unfinished():
        return [job for job in session.jobs if job.status != JobStatus.DONE]

    # The end of the curation queues the rest of the separation: the project waits for all of it.
    while len(unfinished()) > 1:
        finish_job(window.queue, unfinished()[0])
        assert moved == []
    finish_job(window.queue, unfinished()[0])
    assert moved == [work_paths.root] and session.root == target
    assert not session.is_promotion_pending and session.can_finish


def test_with_a_name_there_is_no_pending_promotion(window):
    request = NewWorkRequest("https://example.com/v", "Nocturno", False, False, mode=MODE_PIANO_SOLO)
    session = window.tasks.start_import(request)
    assert not session.is_promotion_pending
    finish_job(window.queue, session.fetch_job)
    assert session.can_finish


def test_forget_root_drops_the_sessions_and_dialogs_of_that_work(window, work_paths):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    assert session in window.tasks.sessions
    window.tasks.forget_root(work_paths.root)
    assert window.tasks.sessions == []
    assert session not in window.tasks.dialogs


def test_a_failed_import_stays_so_its_error_can_be_reopened(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    finish_job(window.queue, session.fetch_job, JobStatus.FAILED)
    window.tasks.dialogs[session].close()
    assert session in window.tasks.dialogs


def test_in_the_library_only_the_global_actions_are_enabled(window):
    from zapada.app.shortcuts import SHORTCUTS_BY_ID

    window.show_library()
    for action_id, action in window.actions_by_id.items():
        spec = SHORTCUTS_BY_ID.get(action_id)
        if spec is not None and not spec.is_global:
            assert not action.isEnabled(), action_id
