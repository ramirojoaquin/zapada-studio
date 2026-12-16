"""Jobs panel without a screen: the steps of a work in a column, redo with confirmation, run what is missing, expandable
rows with their log, the strip of other works and the progress in the library."""
import json
import os

import pytest
from curated_work import write_stem_curation
from job_queue_double import held_queue
from mix_work import mark_separation_done
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.errors import ErrorInfo
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works.work import WorkPaths


def write_file(path, text="x", mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


@pytest.fixture
def work_paths(tmp_path):
    paths = WorkPaths(tmp_path / "work")
    write_file(paths.work_file, json.dumps({"title": "Nocturne", "source_url": "https://example.com/v"}), 1000)
    write_file(paths.video_dir / "original.mkv", "video", 1000)
    write_file(paths.audio_file, "wav", 1000)
    write_manifest(paths.stems_manifest_file, StemsManifest(
        44100, [StemEntry("piano", "piano.flac", "m", -20.0)], split_sources=["vocals", "drums"]))
    write_stem_curation(paths, {"piano": -20.0})
    # The notes of the piano, written after its separated track.
    write_file(paths.notes_file("piano-stem"), "notes")
    write_file(paths.midi_file("piano-stem"), "MThd")
    mark_separation_done(paths)
    return paths


@pytest.fixture
def panel(qtbot, tmp_path, monkeypatch):
    job_queue = held_queue()
    app_settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    view = JobsPanel(job_queue, PipelineRunner(job_queue, app_settings))
    qtbot.addWidget(view)
    view.task_requested.connect(lambda request: request.enqueue())
    view.resize(900, 700)
    view.show()
    return view


def enqueue_in_another_work(panel, root, title):
    """A job of another work, with the title the queue remembers for the strip."""
    return panel.queue.enqueue("Transcribe notes", ["transcribe-tracks", str(root)], root, "transcribe-tracks", None,
                               title)


def test_shows_the_state_of_each_step(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    rows = panel.pipeline_view.rows
    assert rows["fetch"].status.text().startswith("Done")
    assert rows["transcribe-tracks"].action.text() == "Redo"
    assert rows["analyze"].action.text() == "Run"
    assert rows["score"].action.isEnabled()
    assert panel.pipeline_view.remaining_button.isVisible()
    assert "spectrogram of the full mix" in panel.pipeline_view.remaining_button.toolTip().lower()


def test_redo_asks_for_confirmation_and_backs_up_first(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    row = panel.pipeline_view.rows["transcribe-tracks"]
    row.action.click()
    assert row.confirm_box.isVisible()
    assert "piano-stem.notes.json" in row.confirm_text.text()
    assert "backups" in row.confirm_text.text()
    assert panel.queue.jobs == []
    row.keep_button.click()
    assert not row.confirm_box.isVisible()
    assert panel.queue.jobs == []
    row.action.click()
    row.confirm_button.click()
    [job] = panel.queue.jobs
    assert job.stage == "transcribe-tracks"
    assert job.arguments == ["transcribe-tracks", str(work_paths.root), "--redo"]
    assert job.work_title == "Nocturne"
    assert row.action.text() == "Cancel"
    job.before_start(job)
    backups = list((work_paths.transcription_dir / "backups").iterdir())
    assert len(backups) == 1 and backups[0].name.endswith("-transcribe-tracks")
    assert "backups" in job.log


def test_redoing_the_fetch_warns_the_video_is_not_copied(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    row = panel.pipeline_view.rows["fetch"]
    row.action.click()
    assert "original.mkv" in row.confirm_text.text()
    assert "without a copy" in row.confirm_text.text()
    row.confirm_button.click()
    assert panel.queue.jobs[0].arguments[-1] == "--force"


def test_run_what_is_missing_queues_the_steps_and_the_row_shows_the_progress(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    panel.pipeline_view.remaining_button.click()
    stages = [job.stage for job in panel.queue.jobs]
    assert stages == ["analyze", "beats", "chords", "structure"]
    assert not panel.pipeline_view.remaining_button.isVisible()
    assert panel.pipeline_view.rows["chords"].status.text() == "Queued"
    analysis = panel.queue.jobs[0]
    analysis.status, analysis.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(analysis, '@@zapada-progress {"event": "plan", "steps": [{"id": "cqt", "weight": 1}]}\n'
                         '@@zapada-progress {"event": "progress", "step": "cqt", "done": 40, "total": 100, '
                         '"unit": "blocks", "rate": 20.0, "remaining": 3.0}\n', is_final=False)
    row = panel.pipeline_view.rows["analyze"]
    assert row.action.text() == "Cancel"
    assert row.track_box.isVisible()
    assert row.status.text() == "Running 40%  ·  0:03 left"
    assert not panel.pipeline_view.rows["chords"].track_box.isVisible()


def test_each_step_has_a_single_state_line(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    rows = panel.pipeline_view.rows
    assert rows["transcribe-tracks"].status.text().startswith("Done ")
    assert rows["analyze"].status.text() == "Not run"
    assert not rows["analyze"].track_box.isVisible()
    for row in rows.values():
        assert "ipeline" not in row.status.text() and "ipeline" not in row.label.text()


def test_the_done_step_says_how_long_it_took(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    job = panel.pipeline_view.runner.run_stage(work_paths.root, "transcribe-tracks")
    panel.queue._finish(job, JobStatus.DONE, exit_code=0)
    job.started_at, job.finished_at = 100.0, 122.0
    panel.pipeline_view.refresh()
    assert panel.pipeline_view.rows["transcribe-tracks"].status.text().endswith(" in 0:22")


def test_a_click_on_the_row_expands_substeps_and_log(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    job = panel.pipeline_view.runner.run_stage(work_paths.root, "analyze")
    job.status, job.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(job, '@@zapada-progress {"event": "plan", "steps": [{"id": "cqt", "weight": 1}]}\n',
                         is_final=False)
    row = panel.pipeline_view.rows["analyze"]
    assert not row.is_expanded and not row.detail_box.isVisible()
    QTest.mouseClick(row.header_area, Qt.MouseButton.LeftButton, pos=row.header_area.rect().center())
    assert row.is_expanded and row.detail_box.isVisible()
    assert row.steps.rows and row.log is not None
    assert row.log.download_button.isVisible()
    QTest.mouseClick(row.header_area, Qt.MouseButton.LeftButton, pos=row.header_area.rect().center())
    assert not row.is_expanded


def test_the_row_button_does_not_expand_it(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    row = panel.pipeline_view.rows["analyze"]
    QTest.mouseClick(row.action, Qt.MouseButton.LeftButton)
    assert not row.is_expanded
    assert panel.queue.jobs[0].stage == "analyze"


def test_a_row_without_runs_says_so_when_expanded(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    row = panel.pipeline_view.rows["analyze"]
    QTest.mouseClick(row.chevron, Qt.MouseButton.LeftButton)
    assert row.is_expanded and row.no_run_label.isVisible() and row.log is None


def test_a_failed_step_shows_the_error_and_retry(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    job = panel.pipeline_view.runner.run_stage(work_paths.root, "analyze")
    job.status, job.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(job, '@@zapada-progress {"event": "fail", "step": "cqt", "error": "out of memory"}\n',
                         is_final=True)
    job.error = ErrorInfo(detail="out of memory")
    panel.queue._finish(job, JobStatus.FAILED, exit_code=1)
    row = panel.pipeline_view.rows["analyze"]
    assert row.status.text().startswith("Failed: ") and "out of memory" in row.status.text()
    assert row.action.text() == "Retry"
    panel.reveal_job(job, open_log=True)
    assert row.is_expanded and row.log.is_open


def test_downloading_the_log_saves_it_in_the_chosen_file(qtbot, panel, work_paths, tmp_path, monkeypatch):
    panel.set_work(work_paths.root, "Nocturne")
    job = panel.pipeline_view.runner.run_stage(work_paths.root, "analyze")
    panel.queue._consume(job, "line one\nline two\n", is_final=False)
    target = tmp_path / "analysis.log"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(target), ""))
    row = panel.pipeline_view.rows["analyze"]
    row.set_expanded(True)
    # The step list no longer fits in the panel: the expanded log takes its height when the layout is processed.
    qtbot.waitUntil(lambda: row.log.download_button.height() > 0)
    QTest.mouseClick(row.log.download_button, Qt.MouseButton.LeftButton)
    assert target.read_text() == job.log and "line two" in job.log


def test_a_cancelled_log_download_writes_nothing(panel, work_paths, monkeypatch):
    panel.set_work(work_paths.root, "Nocturne")
    panel.pipeline_view.runner.run_stage(work_paths.root, "analyze")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: ("", ""))
    row = panel.pipeline_view.rows["analyze"]
    row.set_expanded(True)
    assert row.log.download() is None


def test_complete_what_is_missing_hides_when_nothing_is_missing(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    button = panel.pipeline_view.remaining_button
    assert button.isVisible() and button.text() == "Complete missing steps"
    button.click()
    assert not button.isVisible()


def test_the_strip_lists_only_what_runs_or_waits_in_other_works(panel, work_paths, tmp_path):
    other_root = tmp_path / "other"
    other_root.mkdir()
    panel.set_work(work_paths.root, "Nocturne")
    assert not panel.other_works.isVisible()
    panel.pipeline_view.runner.run_stage(work_paths.root, "analyze")
    assert not panel.other_works.isVisible()
    other_job = enqueue_in_another_work(panel, other_root, "Vals")
    other_job.status, other_job.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(other_job,
                         '@@zapada-progress {"event": "plan", "steps": [{"id": "transcribe", "weight": 1}]}\n'
                         '@@zapada-progress {"event": "progress", "step": "transcribe", "done": 40, "total": 100, '
                         '"unit": "blocks"}\n',
                         is_final=False)
    assert panel.other_works.isVisible()
    [button] = panel.other_works.buttons.values()
    assert button.text() == "Also running: Vals · Transcribe the notes 40%"
    panel.queue._finish(other_job, JobStatus.DONE, exit_code=0)
    assert not panel.other_works.isVisible()


def test_a_click_on_the_strip_switches_the_panel_to_that_work(panel, work_paths, tmp_path):
    other_root = tmp_path / "other"
    (other_root / "Transcription").mkdir(parents=True)
    panel.set_work(work_paths.root, "Nocturne")
    enqueue_in_another_work(panel, other_root, "Vals")
    [button] = panel.other_works.buttons.values()
    assert button.text().startswith("Queued: Vals")
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert panel.pipeline_view.root == other_root
    assert panel.pipeline_view.title_label.text() == "Vals"
    assert not panel.other_works.isVisible()
    panel.set_work(work_paths.root, "Nocturne")
    assert panel.other_works.isVisible()


def test_show_import_progress_only_with_an_active_fetch(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    requests = []
    panel.import_requested.connect(requests.append)
    assert not panel.pipeline_view.progress_button.isVisible()
    job = panel.pipeline_view.runner.run_stage(work_paths.root, "fetch", extra_arguments=("--force",))
    assert panel.pipeline_view.progress_button.isVisible()
    QTest.mouseClick(panel.pipeline_view.progress_button, Qt.MouseButton.LeftButton)
    assert requests == [job]


def test_the_library_repaints_only_when_the_pixel_changes(qtbot):
    from pathlib import Path

    from zapada.app.library.library_view import LibraryModel
    model = LibraryModel()
    changes = []
    model.dataChanged.connect(lambda first, _last: changes.append(first.row()))
    from zapada.works import library
    root = Path("/works/a")
    model.set_entries([library.WorkEntry(root, "A", False, 10.0, "")])
    model.set_activity({root: 0.5})
    model.set_activity({root: 0.5001})
    assert changes == [0]
    model.set_activity({})
    assert changes == [0, 0]
    assert model.activity_fraction(root) == (False, None)


def test_the_steps_take_the_whole_width(panel, work_paths):
    panel.set_work(work_paths.root, "Nocturne")
    QApplication.processEvents()
    assert panel.pipeline_view.width() > panel.width() * 0.9


def test_the_hidden_steps_view_reads_the_disk_only_when_it_shows_again(panel, work_paths, monkeypatch):
    panel.set_work(work_paths.root, "Nocturne")
    view = panel.pipeline_view
    refreshes = []
    original = view.refresh
    monkeypatch.setattr(view, "refresh", lambda: refreshes.append(1) or original())
    panel.hide()
    panel.queue.enqueue("Analyze", ["analyze", str(work_paths.root)], work_paths.root, "analyze")
    assert refreshes == [] and view.is_stale
    panel.show()
    assert refreshes and view.rows["analyze"].status.text() == "Queued"
