"""Regression of the hung close: a job that fails to start (missing tool) does not leave the queue active, so closing
the window does not open the modal "jobs running" question and the test does not hang."""
from __future__ import annotations

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QMessageBox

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
    job = window.queue.enqueue("Herramienta inexistente", ["transcribe-audio", str(tmp_path)], tmp_path,
                               "transcribe-audio", None, "Obra")

    def cancel_until_idle() -> bool:
        window.queue.cancel_all()
        return not window.queue.has_active_jobs()

    qtbot.waitUntil(cancel_until_idle, timeout=10000)
    assert job.status in (JobStatus.FAILED, JobStatus.CANCELLED)
    assert window.close()
    assert questions == []
