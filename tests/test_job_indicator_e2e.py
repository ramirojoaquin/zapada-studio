"""Job progress indicator in the top bar: with real clicks, in the work view and in the library.

The jobs are the real queue's, with processes that run nothing (job_queue_double): progress comes in as protocol events
(zapada.progress) through the same path the queue uses and is announced with the same signals."""
from __future__ import annotations

import json

import pytest
from job_queue_double import IdleProcess, end_job, job_process
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import apply_event
from zapada.errors import ErrorInfo
from zapada.progress import PREFIX


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    window.queue.create_process = IdleProcess
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments: QMessageBox.StandardButton.Yes)
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.show()
    window.jobs_dock.hide()
    yield window
    window.work_view.shutdown()


def indicator(window):
    return window.header.job_indicator


def enqueue_part_transcription(window, tmp_path, track: str = "guitar", root_name: str = "obra"):
    root = tmp_path / root_name
    return window.queue.enqueue("Transcribe the part", ["transcribe-track", "--track", track], root,
                                "transcribe-track", None, "Obra")


def report(window, job, fraction: float) -> None:
    """A progress event like the ones the queue reads from the process output."""
    now = window.queue.clock()
    if not job.steps:
        apply_event(job, {"event": "plan", "steps": [{"id": "transcribe", "weight": 1.0}]}, now)
        apply_event(job, {"event": "start", "step": "transcribe"}, now)
    apply_event(job, {"event": "progress", "step": "transcribe", "done": fraction * 100, "total": 100,
                      "unit": "segments"}, now)
    window.queue.job_changed.emit(job)


ENGINE_CRASH = ErrorInfo(detail="engine crashed")


def fail(window, job, error: ErrorInfo = ENGINE_CRASH) -> None:
    """The step reports its failure and its process exits with an error, as a real one does."""
    process = job_process(window.queue, job)
    process.print_text(PREFIX + json.dumps({"event": "fail", "step": "transcribe", "error": error.to_payload()}) + "\n")
    process.end(1)


def click(widget) -> None:
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)


def test_without_jobs_the_indicator_is_hidden(window):
    assert indicator(window).isHidden()


def test_a_running_job_shows_its_name_percentage_and_bar_in_the_library(window, tmp_path):
    assert window.stack.currentWidget() is window.library_view
    job = enqueue_part_transcription(window, tmp_path)
    report(window, job, 0.42)
    chip = indicator(window).chip
    assert indicator(window).isVisible()
    assert chip.text() == "Transcribing Guitar 42%"
    assert chip.bar_percent == 42
    assert "\n" not in chip.toolTip()
    report(window, job, 0.5)
    assert chip.text() == "Transcribing Guitar 50%" and chip.bar_percent == 50


def test_waiting_jobs_add_a_counter(window, tmp_path):
    first = enqueue_part_transcription(window, tmp_path, "guitar")
    report(window, first, 0.1)
    enqueue_part_transcription(window, tmp_path, "bass", "otra")
    enqueue_part_transcription(window, tmp_path, "drums", "tercera")
    assert indicator(window).chip.text().endswith("10% +2")


def test_a_click_opens_the_jobs_panel(window, tmp_path):
    job = enqueue_part_transcription(window, tmp_path)
    report(window, job, 0.3)
    assert window.jobs_dock.isHidden()
    click(indicator(window).chip)
    assert window.jobs_dock.isVisible()


def test_the_indicator_goes_away_when_the_job_finishes(window, tmp_path):
    job = enqueue_part_transcription(window, tmp_path)
    report(window, job, 1.0)
    assert indicator(window).isVisible()
    end_job(window.queue, job)
    assert indicator(window).isHidden()


def test_a_failed_job_stays_red_with_its_reason_until_dismissed(window, tmp_path):
    job = enqueue_part_transcription(window, tmp_path)
    report(window, job, 0.6)
    fail(window, job, ErrorInfo("source-invalid", {"source": "x"}))
    chip = indicator(window).chip
    assert indicator(window).isVisible()
    assert chip.property("tone") == "failed"
    assert chip.text().startswith("Transcribing Guitar failed: ")
    assert chip.bar_percent is None
    assert indicator(window).close_button.isVisible()
    click(indicator(window).close_button)
    assert indicator(window).isHidden()
    assert window.jobs_dock.isHidden()


def test_a_click_on_a_failed_job_opens_the_panel_and_clears_the_indicator(window, tmp_path):
    job = enqueue_part_transcription(window, tmp_path)
    report(window, job, 0.6)
    fail(window, job)
    assert indicator(window).chip.property("tone") == "failed"
    click(indicator(window).chip)
    assert window.jobs_dock.isVisible()
    assert indicator(window).isHidden()
    assert window.failed_job is None


def test_a_failure_while_other_jobs_run_waits_for_the_queue_to_empty(window, tmp_path):
    failing = enqueue_part_transcription(window, tmp_path, "guitar")
    other = enqueue_part_transcription(window, tmp_path, "bass", "otra")
    report(window, failing, 0.2)
    report(window, other, 0.7)
    fail(window, failing)
    assert indicator(window).chip.text() == "Transcribing Bass 70%"
    end_job(window.queue, other)
    assert indicator(window).chip.property("tone") == "failed"


def test_the_indicator_follows_the_work_view_header(window, tmp_path):
    job = enqueue_part_transcription(window, tmp_path)
    report(window, job, 0.25)
    window.header.set_work_mode(True, "Obra")
    assert indicator(window).isVisible()
    assert indicator(window).geometry().right() <= window.header.width()
    click(indicator(window).chip)
    assert window.jobs_dock.isVisible()


def test_the_text_follows_the_language(window, tmp_path):
    job = enqueue_part_transcription(window, tmp_path)
    report(window, job, 0.4)
    install_language("es")
    assert indicator(window).chip.text() == "Transcribiendo Guitarra 40%"
