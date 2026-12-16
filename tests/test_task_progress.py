"""Progress dialog of an import without processes: the plan events come in through JobQueue._consume, the rows appear in
order, each state shows and the pipeline is queued only when the fetch ends."""
import io
import json
import os
from dataclasses import replace

import pytest
from job_queue_double import held_queue
from mix_work import make_mix_work, write_tone
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QMessageBox

from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.tasks.import_session import ImportSession, NewWorkRequest
from zapada.app.tasks.jobs import JobStatus, StepStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_coordinator import TaskCoordinator
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.app.tasks.task_session import TaskSession
from zapada.audio.analyze_tracks import analyze_tracks
from zapada.chords.document import ChordsDocument, ChordSegment, write_chords_file
from zapada.errors import ErrorInfo
from zapada.progress import ProgressReporter
from zapada.separation.stems import StemEntry, read_manifest, write_manifest
from zapada.works import pipeline
from zapada.works.work import WorkPaths

PLAN = ["metadata", "download-video", "merge"]
# Every recording is separated: the separation of the mix, its curation, the analysis and the beat are queued, and
# what the curation decides is announced as pending until it ends.
# The spectrogram of the full mix runs early (it only reads audio.wav); the spectrograms of the separated tracks come
# after the separation steps; the score is made on demand, so it is not listed.
IMPORT_ROWS = ["General separation", "Recognize the instruments", "Spectrogram of the full mix", "Find the beat",
               "Fine separation: vocals", "Transcribe the lyrics", "Fine separation: drums",
               "Fine separation: the rest", "Spectrogram of the separated tracks", "Transcribe the notes",
               "Work out the chords",
               "Find verses and choruses"]
# The dialog lists them under their phases: Separate, Listen, Transcribe.
IMPORT_ROWS_BY_PHASE = ["General separation", "Recognize the instruments", "Fine separation: vocals",
                        "Fine separation: drums", "Fine separation: the rest", "Spectrogram of the full mix",
                        "Find the beat", "Spectrogram of the separated tracks", "Work out the chords",
                        "Find verses and choruses", "Transcribe the lyrics", "Transcribe the notes"]
IMPORT_JOBS = ["separate-stems", "curate-stems", "analyze", "beats"]


def event_line(**fields):
    return "@@zapada-progress " + json.dumps(fields) + "\n"


def plan(*steps):
    return event_line(event="plan", steps=[{"id": step, "weight": 1} for step in steps])


@pytest.fixture
def app_settings(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


@pytest.fixture
def job_queue():
    return held_queue()


@pytest.fixture
def work_paths(tmp_path):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Nocturne"}))
    return paths


def start_job(job_queue, job):
    job.status = JobStatus.RUNNING
    job.started_at = job_queue.clock()


def finish_job(job_queue, job, status=JobStatus.DONE):
    job_queue._finish(job, status, exit_code=0 if status == JobStatus.DONE else 1)


@pytest.fixture
def import_dialog(qtbot, job_queue, app_settings, work_paths):
    runner = PipelineRunner(job_queue, app_settings)
    job = job_queue.enqueue("Import: Nocturne", ["fetch", "https://example.com/v", str(work_paths.root)],
                           work_paths.root, "fetch", work_title="Nocturne")
    request = NewWorkRequest("https://example.com/v", "Nocturne", False)
    session = ImportSession(job_queue, runner, request, "Nocturne", work_paths.root, job)
    dialog = TaskProgressDialog(session)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def row_texts(dialog):
    return [row.label.text() for row in dialog.step_rows]


def metas(dialog):
    """The right side of each row: the time a step took, or its state."""
    return [row.meta.text() for row in dialog.step_rows]


def test_the_rows_follow_the_plan_events_and_not_a_fixed_list(import_dialog, job_queue):
    session = import_dialog.session
    assert row_texts(import_dialog)[0] == "Download"
    start_job(job_queue, session.fetch_job)
    job_queue._consume(session.fetch_job, plan("metadata", "other-step-new", "merge"), is_final=False)
    assert row_texts(import_dialog)[:3] == ["Read the video information", "other-step-new", "Merge video and audio"]
    assert [row.label for row in session.rows()[3:]] == IMPORT_ROWS
    assert row_texts(import_dialog)[3:] == IMPORT_ROWS_BY_PHASE
    assert metas(import_dialog) == ["Pending"] * (len(PLAN) + len(IMPORT_ROWS))


def test_states_of_each_step_in_order(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, plan(*PLAN), is_final=False)
    job_queue._consume(job, event_line(event="start", step="metadata") + event_line(event="done", step="metadata")
                  + event_line(event="start", step="download-video")
                  + event_line(event="progress", step="download-video", done=25, total=100, unit="bytes"), False)
    done, running, pending = import_dialog.step_rows[:3]
    assert done.row.status == StepStatus.DONE and done.meta.text() == "0:00"
    assert running.row.status == StepStatus.RUNNING
    assert running.detail.text().startswith("25%")
    assert not running.track.isHidden() and done.track.isHidden() and pending.track.isHidden()
    assert running.property("state") == "running"
    assert pending.meta.text() == "Pending"
    assert import_dialog.background_button.isVisible()
    assert not import_dialog.close_button.isVisible()


def test_a_step_without_a_total_is_indeterminate(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, plan(*PLAN) + event_line(event="start", step="metadata"), is_final=False)
    assert import_dialog.step_rows[0].row.status == StepStatus.RUNNING
    assert import_dialog.step_rows[0].track.target is None


def test_failure_shows_the_error_and_retry_queues_again(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, plan(*PLAN) + event_line(event="start", step="metadata")
                  + event_line(event="fail", step="metadata", error="no network"), is_final=False)
    finish_job(job_queue, job, JobStatus.FAILED)
    row = import_dialog.step_rows[0]
    assert metas(import_dialog)[0] == "Failed"
    assert row.error.text() == "The step failed"
    assert row.error.toolTip() == "no network"
    assert not row.error.isHidden()
    assert not row.retry_button.isHidden()
    assert import_dialog.retry_button.isVisible()
    assert not import_dialog.final_button.isEnabled()
    assert metas(import_dialog)[-2:] == ["Not run", "Not run"]
    assert "failed" in import_dialog.status_label.text().lower()
    row.retry_button.click()
    new_job = import_dialog.session.fetch_job
    assert new_job is not job and new_job.status == JobStatus.QUEUED
    assert new_job.arguments == job.arguments
    assert import_dialog.session.jobs == [new_job]
    assert metas(import_dialog) == ["Pending"] * len(import_dialog.step_rows)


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
    separation, _curation, analysis, _beats = session.jobs[1:]
    finish_job(job_queue, separation, JobStatus.FAILED)
    import_dialog.retry_failed()
    assert [job.stage for job in session.jobs[1:]] == IMPORT_JOBS
    assert separation not in session.jobs and session.jobs[3] is analysis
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
    assert import_dialog.status_label.text().startswith("Finished")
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
    assert len(import_dialog.step_rows) == len(PLAN) + len(IMPORT_ROWS)


def test_the_dialog_can_be_reopened_and_shows_the_progress_made(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, plan(*PLAN) + event_line(event="start", step="metadata")
                  + event_line(event="done", step="metadata"), is_final=False)
    import_dialog.close()
    import_dialog.show()
    assert metas(import_dialog)[0] == "0:00"
    assert import_dialog.work_label.text() == "Nocturne"
    assert import_dialog.counter_label.text().startswith("1 of 15 steps")


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch, work_paths):
    app_settings = AppSettings(QSettings(str(tmp_path / "window.ini"), QSettings.Format.IniFormat))
    window = MainWindow(app_settings)
    qtbot.addWidget(window)
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    monkeypatch.setattr(TaskCoordinator, "_target_folder", staticmethod(lambda request: work_paths.root))
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments, **options: QMessageBox.StandardButton.Yes)
    return window


def import_and_finish_the_fetch(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturne", True))
    assert session.pending_stages
    assert window.tasks.dialogs[session].isVisible()
    finish_job(window.queue, session.fetch_job)
    return session


def test_the_pipeline_is_queued_only_when_the_fetch_ends(window):
    session = import_and_finish_the_fetch(window)
    assert [job.stage for job in session.jobs] == ["fetch", *IMPORT_JOBS]
    group = window.queue.group_of(session.jobs[1])
    assert group is not None and group.label == "Import work"
    assert session.pending_stages == []


def test_if_the_fetch_fails_the_pipeline_is_not_queued(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturne", True))
    finish_job(window.queue, session.fetch_job, JobStatus.FAILED)
    assert [job.stage for job in session.jobs] == ["fetch"]
    assert session.is_blocked and not session.is_active


def test_reopening_the_dialog_from_the_library_card(window, work_paths):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturne", True))
    dialog = window.tasks.dialogs[session]
    dialog.close()
    assert not dialog.isVisible()
    window.library_view.import_requested.emit(work_paths.root)
    assert dialog.isVisible()


def test_the_jobs_panel_button_reopens_the_dialog(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturne", True))
    dialog = window.tasks.dialogs[session]
    dialog.close()
    window.jobs_panel.set_work(session.root, "Nocturne")
    button = window.jobs_panel.pipeline_view.progress_button
    assert not button.isHidden()
    button.click()
    assert dialog.isVisible()


def announce_audio(window, job):
    window.queue.job_milestone.emit(job, "audio")


def test_with_the_audio_ready_only_the_steps_that_need_it_start(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturne", True))
    start_job(window.queue, session.fetch_job)
    announce_audio(window, session.fetch_job)
    assert [job.stage for job in session.jobs] == ["fetch", *IMPORT_JOBS]
    assert session.pending_stages == []
    finish_job(window.queue, session.fetch_job)
    assert [job.stage for job in session.jobs] == ["fetch", *IMPORT_JOBS]


def test_another_milestone_or_a_repeated_notice_does_not_queue_more(window):
    request = NewWorkRequest("https://example.com/v", "Nocturne", True)
    session = window.tasks.start_import(request)
    window.queue.job_milestone.emit(session.fetch_job, "other")
    assert len(session.jobs) == 1
    announce_audio(window, session.fetch_job)
    announce_audio(window, session.fetch_job)
    assert [job.stage for job in session.jobs] == ["fetch", *IMPORT_JOBS]


def test_the_unnamed_project_is_created_when_no_import_job_is_left(window, monkeypatch, work_paths):
    target = work_paths.root.parent / "project"
    moved = []
    monkeypatch.setattr(TaskCoordinator, "_promote_to_project", lambda self, source: moved.append(source) or target)
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "", False))
    assert session.is_promotion_pending
    start_job(window.queue, session.fetch_job)
    announce_audio(window, session.fetch_job)
    finish_job(window.queue, session.fetch_job)
    assert moved == [] and not session.can_finish

    def unfinished():
        return [job for job in session.jobs if job.status != JobStatus.DONE]

    def finish_with_output(job):
        """The simulated chords and sections leave their file, so their follow-ups have nothing left to do."""
        for stage, path in (("chords", work_paths.chords_file), ("structure", work_paths.structure_file)):
            if job.stage == stage:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}", encoding="utf-8")
        finish_job(window.queue, job)

    # The end of the curation queues the rest of the separation: the project waits for all of it.
    while len(unfinished()) > 1:
        finish_with_output(unfinished()[0])
        assert moved == []
    finish_with_output(unfinished()[0])
    assert moved == [work_paths.root] and session.root == target
    assert not session.is_promotion_pending and session.can_finish


def test_with_a_name_there_is_no_pending_promotion(window):
    request = NewWorkRequest("https://example.com/v", "Nocturne", False)
    session = window.tasks.start_import(request)
    assert not session.is_promotion_pending
    finish_job(window.queue, session.fetch_job)
    assert session.can_finish


def test_forget_root_drops_the_sessions_and_dialogs_of_that_work(window, work_paths):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturne", True))
    assert session in window.tasks.sessions
    window.tasks.forget_root(work_paths.root)
    assert window.tasks.sessions == []
    assert session not in window.tasks.dialogs


def test_a_failed_import_stays_so_its_error_can_be_reopened(window):
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturne", True))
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


def add_track(paths, name, frequency):
    """A separation step that ends: its new track is in the mix, without a spectrogram yet."""
    write_tone(paths.stems_dir / f"{name}.wav", frequency, 1.0)
    manifest = read_manifest(paths.stems_manifest_file)
    write_manifest(paths.stems_manifest_file, replace(
        manifest, stems=[*manifest.stems, StemEntry(name, f"{name}.wav", "test", -20.0)]))


@pytest.fixture
def separating(tmp_path, job_queue, app_settings):
    """A session in the middle of the separation: the drums and "other" still running or queued, and the spectrograms
    of the tracks the curation gave."""
    paths = make_mix_work(tmp_path / "band", seconds=1.0)
    runner = PipelineRunner(job_queue, app_settings)
    jobs = [job_queue.enqueue(stage, [stage, str(paths.root)], paths.root, stage)
            for stage in ("separate-drums", "separate-others", "analyze-tracks")]
    return paths, TaskSession(job_queue, runner, "Separating instruments", "Band", paths.root, jobs)


def test_each_separation_that_ends_computes_the_spectrograms_of_its_tracks(separating, job_queue):
    paths, session = separating
    drums, others, analysis = session.jobs
    start_job(job_queue, analysis)
    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1)
    start_job(job_queue, drums)
    add_track(paths, "drums", 80.0)
    finish_job(job_queue, drums)
    session.refresh_follow_ups(drums)
    # The running batch did not see the new track: it waits for it to end.
    assert session.jobs[2] is analysis
    finish_job(job_queue, analysis)
    session.refresh_follow_ups(analysis)
    rerun = session.jobs[2]
    assert rerun is not analysis and rerun.stage == "analyze-tracks" and rerun.status == JobStatus.QUEUED
    assert [job.stage for job in session.jobs] == ["separate-drums", "separate-others", "analyze-tracks"]

    # Queued, the batch will see the tracks of "other" when it starts: nothing is queued twice.
    start_job(job_queue, others)
    add_track(paths, "piano", 440.0)
    finish_job(job_queue, others)
    session.refresh_follow_ups(others)
    assert session.jobs[2] is rerun


def test_with_every_track_drawn_no_batch_runs_again(separating, job_queue):
    paths, session = separating
    drums, _others, analysis = session.jobs
    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1)
    finish_job(job_queue, analysis)
    finish_job(job_queue, drums)
    session.refresh_follow_ups(drums)
    assert session.jobs[2] is analysis


def test_a_failed_separation_asks_for_no_spectrogram(separating, job_queue):
    paths, session = separating
    drums, _others, analysis = session.jobs
    finish_job(job_queue, analysis)
    add_track(paths, "drums", 80.0)
    finish_job(job_queue, drums, JobStatus.FAILED)
    session.refresh_follow_ups(drums)
    assert session.jobs[2] is analysis


@pytest.fixture
def transcribing(tmp_path, job_queue, app_settings):
    """A session after the curation: the vocals and "other" being split while the notes of the parts already final
    are transcribed."""
    paths = make_mix_work(tmp_path / "band", seconds=1.0)
    runner = PipelineRunner(job_queue, app_settings)
    jobs = [job_queue.enqueue(stage, [stage, str(paths.root)], paths.root, stage)
            for stage in ("separate-vocals", "transcribe-tracks", "separate-others", "chords", "lyrics", "structure")]
    return paths, TaskSession(job_queue, runner, "Separating instruments", "Band", paths.root, jobs)


def test_each_separation_that_ends_transcribes_the_parts_it_gave_in_the_same_row(transcribing, job_queue,
                                                                                 monkeypatch):
    _paths, session = transcribing
    vocals, transcription, others, *_rest = session.jobs
    monkeypatch.setattr(pipeline, "needs_follow_up", lambda _paths, stage: stage == "transcribe-tracks")
    start_job(job_queue, transcription)
    finish_job(job_queue, vocals)
    session.refresh_follow_ups(vocals)
    # The running transcription did not see the vocals: it runs again once it ends.
    assert session.jobs[1] is transcription
    finish_job(job_queue, transcription)
    session.refresh_follow_ups(transcription)
    rerun = session.jobs[1]
    assert rerun is not transcription and rerun.stage == "transcribe-tracks" and rerun.status == JobStatus.QUEUED
    assert [job.stage for job in session.jobs].count("transcribe-tracks") == 1

    # A queued run will see the units of "other" when it starts: nothing is queued twice.
    finish_job(job_queue, others)
    session.refresh_follow_ups(others)
    assert session.jobs[1] is rerun


def test_a_failed_transcription_runs_again_for_the_parts_of_a_later_separation(transcribing, job_queue, monkeypatch):
    _paths, session = transcribing
    vocals, transcription, *_rest = session.jobs
    monkeypatch.setattr(pipeline, "needs_follow_up", lambda _paths, stage: stage == "transcribe-tracks")
    finish_job(job_queue, transcription, JobStatus.FAILED)
    finish_job(job_queue, vocals)
    session.refresh_follow_ups(vocals)
    assert session.jobs[1] is not transcription and session.jobs[1].status == JobStatus.QUEUED


def test_the_chords_and_the_sections_follow_their_late_inputs(transcribing, job_queue, monkeypatch):
    _paths, session = transcribing
    _vocals, _transcription, others, chords, lyrics, structure = session.jobs
    monkeypatch.setattr(pipeline, "needs_follow_up", lambda _paths, stage: stage in ("chords", "structure"))
    for job in (chords, structure):
        finish_job(job_queue, job)
    finish_job(job_queue, lyrics)
    session.refresh_follow_ups(lyrics)
    assert session.jobs[5] is not structure and session.jobs[5].stage == "structure"
    finish_job(job_queue, others)
    session.refresh_follow_ups(others)
    assert session.jobs[3] is not chords and session.jobs[3].stage == "chords"
    assert [job.stage for job in session.jobs] == ["separate-vocals", "transcribe-tracks", "separate-others",
                                                   "chords", "lyrics", "structure"]


def test_chords_read_from_the_audio_alone_are_redone_once_the_notes_of_the_parts_exist(transcribing, job_queue):
    paths, session = transcribing
    _vocals, transcription, _others, chords, _lyrics, _structure = session.jobs
    finish_job(job_queue, transcription, JobStatus.FAILED)
    write_chords_file(paths.chords_file, ChordsDocument("C major", 440.0, [ChordSegment(0.0, 1.0, "C", 0, None, "")],
                                                        is_audio_only=True))
    finish_job(job_queue, chords)
    session.refresh_follow_ups(chords)
    assert session.jobs[3] is chords
    session.retry(transcription)
    retried = session.jobs[1]
    assert retried is not transcription and retried.stage == "transcribe-tracks"
    notes_file = paths.notes_file("track-guitar")
    notes_file.parent.mkdir(parents=True, exist_ok=True)
    notes_file.write_text("{}", encoding="utf-8")
    # Older than chords.json: only the "audio only" mark of the chords says they lack these notes.
    produced = paths.chords_file.stat().st_mtime
    os.utime(notes_file, (produced - 60, produced - 60))
    finish_job(job_queue, retried)
    session.refresh_follow_ups(retried)
    redo = session.jobs[3]
    assert redo is not chords and redo.stage == "chords" and redo.status == JobStatus.QUEUED


def test_an_import_on_the_processor_leaves_other_on_demand_as_the_setting_says(window, monkeypatch):
    """On the processor the import follows the setting: by default "other" is left on demand (the fetch records it
    and it is not announced); chosen in Settings, or asked by the request, it is split right away."""
    monkeypatch.setattr(AppSettings, "is_on_cpu", property(lambda _settings: True))
    session = window.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturne", True))
    assert "--others-on-demand" in session.fetch_job.arguments
    assert session.request.is_others_separation_wanted is False
    assert "separate-others" not in session.expected_stages
    window.settings.is_others_separation_on_cpu = True
    session = window.tasks.start_import(NewWorkRequest("https://example.com/w", "Etude", True))
    assert "--others-on-demand" not in session.fetch_job.arguments
    assert "separate-others" in session.expected_stages
    window.settings.is_others_separation_on_cpu = False
    session = window.tasks.start_import(NewWorkRequest("https://example.com/x", "Prelude", True,
                                                       is_others_separation_wanted=True))
    assert "--others-on-demand" not in session.fetch_job.arguments


def test_other_split_on_demand_is_followed_by_the_notes_and_chords_of_its_tracks(tmp_path, job_queue, app_settings,
                                                                                 monkeypatch):
    """The Do button of "other" queues only that separation; when it ends, the steps that read its tracks join the
    same dialog (each once, and only if it has something to do)."""
    paths = make_mix_work(tmp_path / "band", seconds=1.0)
    runner = PipelineRunner(job_queue, app_settings)
    request = runner.stage_task(paths.root, "separate-others", "Band")
    session = TaskSession.from_request(job_queue, runner, request, request.enqueue())
    assert [job.stage for job in session.jobs] == ["separate-others"]
    monkeypatch.setattr(pipeline, "needs_follow_up", lambda _paths, stage: stage in ("transcribe-tracks", "chords"))
    finish_job(job_queue, session.jobs[0])
    session.refresh_follow_ups(session.jobs[0])
    assert [job.stage for job in session.jobs] == ["separate-others", "transcribe-tracks", "chords"]
    assert all(job.status == JobStatus.QUEUED for job in session.jobs[1:])
    # A step that ran by hand without new tracks to read brings nobody along.
    assert runner.stage_task(paths.root, "beats", "Band").follow_up_stages == ()


def test_a_skipped_optional_step_says_why_on_its_finished_row(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    reason = ErrorInfo("proxy-skipped")
    job_queue._consume(job, event_line(event="plan", steps=[
        {"id": "proxy", "weight": 1, "group": "prepare-video"},
        {"id": "thumbnail", "weight": 1, "group": "prepare-video"}])
        + event_line(event="skip", step="proxy", error=reason.to_payload())
        + event_line(event="start", step="thumbnail") + event_line(event="done", step="thumbnail"), is_final=False)
    row = import_dialog.step_rows[0]
    assert row.row.status == StepStatus.DONE and row.label.text() == "Prepare the video"
    assert not row.detail.isHidden() and row.retry_button.isHidden()
    assert row.detail.text() == "The playback proxy could not be made: playing the original video"
    assert job.steps[0].skip_reason == reason and not job.steps[0].error


def test_a_step_already_done_is_skipped_without_a_reason(import_dialog, job_queue):
    job = import_dialog.session.fetch_job
    start_job(job_queue, job)
    job_queue._consume(job, event_line(event="plan", steps=[{"id": "proxy", "weight": 1, "group": "prepare-video"}])
                       + event_line(event="skip", step="proxy"), is_final=False)
    row = import_dialog.step_rows[0]
    assert row.row.status == StepStatus.SKIPPED and row.detail.isHidden()


def test_a_failed_fetch_does_not_queue_what_the_separation_leaves_to_do(import_dialog, job_queue):
    """Lyrics, notes and chords are queued when an earlier step ends: after the fetch failed there is no work.json
    for them to read."""
    session = import_dialog.session
    start_job(job_queue, session.fetch_job)
    finish_job(job_queue, session.fetch_job, JobStatus.FAILED)
    queued = [job.stage for job in session.jobs]
    session.pending_stages = ["lyrics"]
    session.start_early_pipeline()
    session.start_pipeline()
    assert [job.stage for job in session.jobs] == queued and session.pending_stages == ["lyrics"]
