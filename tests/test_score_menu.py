"""Score menu of the work bar (real clicks), ScoreActions and TaskSession."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QPushButton

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.tasks.task_session import TaskRequest, TaskSession
from zapada.app.work import score_actions
from zapada.app.work.score_actions import ScoreFormat
from zapada.app.work.stage_bars import ScoreMenuButton
from zapada.runtime import addons
from zapada.works.work import WorkPaths


def create_work(base: Path, name: str, con_midi: bool = True) -> Path:
    root = base / name
    transcription = root / "Transcription"
    (transcription / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    (root / "Video" / "original.mkv").write_text("video")
    document = {"version": 1, "title": name, "duration": 10.0, "created": "2026-01-01T00:00:00+00:00",
                 "source_url": "https://example.com/v", "kind": "video"}
    (transcription / "work.json").write_text(json.dumps(document))
    if con_midi:
        (transcription / "midi" / "piano-stem.notes.json").write_text("{}")
        (transcription / "midi" / "piano-stem.mid").write_bytes(b"MThd-audio")
    return root


def leave_score(root: Path) -> None:
    paths = WorkPaths(root)
    paths.score_dir.mkdir(parents=True, exist_ok=True)
    for suffix in ("musicxml", "tempo.json"):
        (paths.score_dir / f"piano-stem.{suffix}").write_text("<score/>")
    (paths.score_dir / "piano-stem.pdf").write_bytes(b"%PDF-score")


@pytest.fixture(autouse=True)
def has_musescore(monkeypatch):
    monkeypatch.setattr(addons, "is_musescore_available", lambda: True)


def leave_score_without_pdf(root: Path) -> None:
    leave_score(root)
    (WorkPaths(root).score_dir / "piano-stem.pdf").unlink()


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window, before_close_func=lambda widget: widget.queue.cancel_all())
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    return window


def click_on_action(menu, action) -> None:
    menu.popup(menu.mapToGlobal(menu.rect().topLeft()))
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())


def test_the_score_menu_of_the_bar_emits_view_and_each_export_with_clicks(qtbot):
    bar = ScoreMenuButton()
    qtbot.addWidget(bar)
    bar.show()
    with qtbot.waitSignal(bar.score_view_requested, timeout=2000):
        click_on_action(bar.score_menu, bar.view_score_action)
    for extension in ("pdf", "musicxml", "mid"):
        with qtbot.waitSignal(bar.score_export_requested, timeout=2000) as signal:
            click_on_action(bar.score_menu, bar.export_actions[extension])
        assert signal.args == [extension]


def test_the_score_menu_opens_with_a_click_on_the_button(qtbot):
    bar = ScoreMenuButton()
    qtbot.addWidget(bar)
    bar.show()
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(bar.score_menu.isVisible, timeout=2000)
    assert [action.text() for action in bar.score_menu.actions() if action.text()] == [
        "View score", "Export PDF...", "Export MusicXML...", "Export MIDI..."]
    bar.score_menu.close()


def test_viewing_the_ready_score_opens_the_pdf_without_queueing(window, tmp_path, monkeypatch):
    root = create_work(tmp_path, "work")
    leave_score(root)
    opened = []
    monkeypatch.setattr(score_actions, "open_with_system", lambda path: opened.append(path) or True)
    window.score_actions.view(root, "work")
    assert opened == [WorkPaths(root).score_dir / "piano-stem.pdf"]
    assert not window.queue.jobs


def test_viewing_the_missing_score_queues_it_and_opens_it_when_done(window, tmp_path, monkeypatch):
    root = create_work(tmp_path, "work")
    opened = []
    monkeypatch.setattr(score_actions, "open_with_system", lambda path: opened.append(path) or True)
    window.score_actions.view(root, "work")
    # The work is not separated yet: its notes come first from the transcription of its tracks.
    assert [job.stage for job in window.queue.jobs] == ["transcribe-tracks", "score"]
    assert not opened
    leave_score(root)
    for job in list(window.queue.jobs):
        window.queue._finish(job, JobStatus.DONE, exit_code=0)
    assert opened == [WorkPaths(root).score_dir / "piano-stem.pdf"]


def test_exporting_musicxml_writes_it_as_version_3(window, tmp_path, monkeypatch):
    root = create_work(tmp_path, "work")
    leave_score(root)
    destination = tmp_path / "output.musicxml"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), ""))
    messages = []
    window.score_actions.message_posted.connect(lambda text, kind: messages.append(kind))
    (WorkPaths(root).score_dir / "piano-stem.musicxml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<score-partwise version="4.0"><part-list/></score-partwise>\n')
    window.score_actions.export(root, "work", ScoreFormat.MUSICXML)
    assert 'version="3.0"' in destination.read_text()
    assert messages == ["success"]


def test_exporting_the_midi_does_not_generate_the_score(window, tmp_path, monkeypatch):
    root = create_work(tmp_path, "work")
    destination = tmp_path / "output.mid"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), ""))
    window.score_actions.export(root, "work", ScoreFormat.MIDI)
    assert destination.read_bytes() == b"MThd-audio"
    assert not window.queue.jobs


def test_a_copy_error_is_reported_without_breaking(window, tmp_path, monkeypatch):
    root = create_work(tmp_path, "work")
    leave_score(root)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(tmp_path / "no" / "x.pdf"), ""))
    messages = []
    window.score_actions.message_posted.connect(lambda text, kind: messages.append(kind))
    window.score_actions.export(root, "work", ScoreFormat.PDF)
    assert messages == ["error"]


def test_the_session_counts_steps_and_does_the_final_action_when_done(window, tmp_path):
    root = create_work(tmp_path, "work")
    done = []
    requested = TaskRequest(root, "work", lambda: "Generating score",
                         lambda: [window.runner.run_stage(root, "score")], lambda: "Do", lambda: done.append(1))
    session = TaskSession.from_request(window.queue, window.runner, requested, requested.enqueue())
    notices = []
    session.changed.connect(lambda: notices.append(1))
    assert session.heading_text == "Generating score"
    assert session.has_final_action and session.final_text == "Do"
    assert session.is_active and not session.is_succeeded
    assert session.counts() == (0, 1)
    window.queue._finish(session.jobs[0], JobStatus.DONE, exit_code=0)
    assert notices
    assert session.is_succeeded and session.counts() == (1, 1)
    session.finish()
    assert done == [1] and session.has_finished


def test_the_session_retries_the_step_that_failed(window, tmp_path):
    root = create_work(tmp_path, "work")
    job = window.runner.run_stage(root, "score")
    session = TaskSession(window.queue, window.runner, lambda: "x", "work", root, [job])
    window.queue._finish(job, JobStatus.FAILED, exit_code=1)
    assert session.has_failure and not session.is_active
    session.retry(session.failed_row().job)
    assert job not in session.jobs
    assert [job.stage for job in session.jobs] == ["score"]
    assert session.jobs[0].status == JobStatus.QUEUED and session.is_active
    window.queue._finish(session.jobs[0], JobStatus.DONE, exit_code=0)


def create_score_work(base: Path, source: str) -> Path:
    root = create_work(base, "score", con_midi=False)
    document = root / "Transcription" / "work.json"
    contents = json.loads(document.read_text())
    contents["kind"] = "score"
    document.write_text(json.dumps(contents))
    paths = WorkPaths(root)
    paths.score_dir.mkdir(parents=True, exist_ok=True)
    (paths.score_dir / f"{source}.musicxml").write_text("<score/>")
    (paths.score_dir / f"{source}.pdf").write_bytes(b"%PDF-score")
    return root


@pytest.mark.parametrize("source", ["notation", "omr"])
def test_a_score_work_exports_the_one_it_already_has_without_queueing_anything(window, tmp_path, monkeypatch, source):
    root = create_score_work(tmp_path, source)
    destination = tmp_path / "output.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), ""))
    requests = []
    window.score_actions.task_requested.connect(requests.append)
    window.score_actions.export(root, "score", ScoreFormat.PDF)
    assert destination.read_bytes() == b"%PDF-score"
    assert requests == []


def test_the_running_step_shows_which_processor_it_runs_on(window):
    from zapada.app.tasks.jobs import Job, StepProgress, StepStatus
    from zapada.app.tasks.pipeline_view import describe_running

    job = Job(id=1, label="x", arguments=[], status=JobStatus.RUNNING)
    job.steps = [StepProgress(id="transcribe-piano-stem", status=StepStatus.RUNNING, device="cpu")]
    assert "CPU" in describe_running(job, 0.0)


def toast_button(window, text: str):
    return next((button for toast in window.toasts.toasts() for button in toast.findChildren(QPushButton)
                 if button.text() == text), None)


def test_asking_for_the_pdf_without_musescore_offers_the_addon_and_the_click_queues_it(window, tmp_path, monkeypatch):
    root = create_work(tmp_path, "work")
    leave_score_without_pdf(root)
    monkeypatch.setattr(addons, "is_musescore_available", lambda: False)
    window.work_view.paths = WorkPaths(root)
    window.work_view.work_document = {"title": "work"}
    score_button = window.work_view.stage.score_button
    messages = []
    window.work_view.score_actions.message_posted.connect(lambda text, kind: messages.append(kind))
    click_on_action(score_button.score_menu, score_button.view_score_action)
    button = toast_button(window, "Install MuseScore")
    assert button is not None and not messages
    assert not window.queue.jobs
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert [job.arguments for job in window.queue.jobs] == [["install-addon", "musescore"]]


def test_with_musescore_installed_a_missing_pdf_is_engraved_by_running_the_score_again(window, tmp_path, monkeypatch):
    root = create_work(tmp_path, "work")
    leave_score_without_pdf(root)
    opened = []
    monkeypatch.setattr(score_actions, "open_with_system", lambda path: opened.append(path) or True)
    window.score_actions.view(root, "work")
    assert [job.stage for job in window.queue.jobs] == ["score"]
    assert window.queue.jobs[0].arguments[0] == "score" and not opened
    (WorkPaths(root).score_dir / "piano-stem.pdf").write_bytes(b"%PDF-score")
    window.queue._finish(window.queue.jobs[0], JobStatus.DONE, exit_code=0)
    assert opened == [WorkPaths(root).score_dir / "piano-stem.pdf"]
