"""A job that fails to start (missing tool) does not leave the queue active, so closing the window does not open
the modal "jobs running" question and the test does not hang."""
from __future__ import annotations

import sys

from conftest import cancel_jobs_of_open_windows, quitting_when_asked
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.app.tasks import jobs
from zapada.app.tasks.jobs import JobStatus


def test_a_job_that_fails_to_start_leaves_no_active_job_and_closing_never_asks(qtbot, tmp_path, monkeypatch):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.show()
    monkeypatch.setattr(jobs, "RUN_COMMAND", ["/nonexistent/zapada-tool"])
    questions = []
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments, **keywords: questions.append(arguments))
    job = window.queue.enqueue("Missing tool", ["transcribe-piano-stem", str(tmp_path)], tmp_path,
                               "transcribe-piano-stem", None, "Work")

    def cancel_until_idle() -> bool:
        window.queue.cancel_all()
        return not window.queue.has_active_jobs()

    qtbot.waitUntil(cancel_until_idle, timeout=10000)
    assert job.status in (JobStatus.FAILED, JobStatus.CANCELLED)
    assert window.close()
    assert questions == []


def test_a_step_queued_after_the_teardown_cancel_is_cancelled_by_the_close_without_waiting(qtbot, tmp_path,
                                                                                         monkeypatch):
    """The teardown cancels the jobs, pytest-qt processes the pending events and then closes the window: a step queued
    in between makes the close ask whether to quit, which the teardown answers as the user would."""
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.show()
    monkeypatch.setattr(jobs, "RUN_COMMAND", [sys.executable, "-c", "import time; time.sleep(60)"])
    questions = []
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments, **keywords: questions.append(arguments))
    queued = []
    cancel_jobs_of_open_windows()
    QTimer.singleShot(0, lambda: queued.append(window.queue.enqueue(
        "Late step", ["transcribe-piano-stem", str(tmp_path)], tmp_path, "transcribe-piano-stem", None, "Work")))
    QApplication.processEvents()
    assert window.queue.has_active_jobs()
    with quitting_when_asked():
        assert window.close()
    qtbot.waitUntil(lambda: not window.queue.has_active_jobs(), timeout=10000)
    assert queued[0].status == JobStatus.CANCELLED and questions == []
