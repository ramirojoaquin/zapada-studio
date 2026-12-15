"""The "Report a problem" button of a step of the Jobs panel, with real clicks: it shows only for a step that failed or
has sent nothing for a while, and it opens the report dialog with that step attached. Nothing is sent."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from job_queue_double import IdleProcess, enqueue_stage, idle_queue, job_process
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zapada.app.dialogs.problem_report_dialog import ProblemReportDialog
from zapada.app.i18n import install_language
from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.tasks.job_context import build_job_context
from zapada.app.tasks.jobs import STALL_THRESHOLD_SECONDS, JobStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.ui.workers import wait_for_background_work
from zapada.app.work import work_loader
from zapada.progress import PREFIX

STAGE = "separate-others"


def click(widget) -> None:
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(widget.width() // 2, widget.height() // 2))


def emit(job_queue, job, **event) -> None:
    job_queue._consume(job, PREFIX + json.dumps(event) + "\n", False)


@pytest.fixture(autouse=True)
def isolated_state(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    yield
    wait_for_background_work()
    work_loader.shutdown_process_pool()


@pytest.fixture
def clock():
    return [1000.0]


@pytest.fixture
def panel(qtbot, tmp_path, clock):
    job_queue = idle_queue(has_gpu=lambda: False, clock=lambda: clock[0])
    app_settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    view = JobsPanel(job_queue, PipelineRunner(job_queue, app_settings))
    qtbot.addWidget(view)
    view.resize(900, 700)
    view.show()
    root = tmp_path / "work"
    root.mkdir()
    (root / "work.json").write_text(json.dumps({"title": "Nocturne"}), encoding="utf-8")
    view.set_work(root, "Nocturne")
    return view


def start_separation(panel):
    job = enqueue_stage(panel.queue, panel.pipeline_view.root, STAGE)
    emit(panel.queue, job, event="plan", steps=[{"id": STAGE, "weight": 1}])
    emit(panel.queue, job, event="start", step=STAGE)
    emit(panel.queue, job, event="device", step=STAGE, device="cpu")
    emit(panel.queue, job, event="progress", step=STAGE, done=3, total=14, unit="blocks", rate=None, remaining=None)
    panel.pipeline_view.refresh()
    return job


def test_the_button_is_hidden_while_the_step_sends_news(panel, clock):
    job = start_separation(panel)
    row = panel.pipeline_view.rows[STAGE]
    clock[0] += STALL_THRESHOLD_SECONDS - 5
    panel.pipeline_view.tick()
    assert "Still working" not in row.status.text()
    assert not row.report_button.isVisible()
    assert job.status == JobStatus.RUNNING


def test_a_stalled_step_says_so_and_the_button_opens_the_report_with_its_context(panel, clock, qtbot):
    job = start_separation(panel)
    job_process(panel.queue, job).print_text(f"reading {Path.home()}/library/Nocturne/Transcription/stems/other.flac\n")
    row = panel.pipeline_view.rows[STAGE]
    clock[0] += STALL_THRESHOLD_SECONDS + 15
    panel.pipeline_view.tick()
    assert "Still working, no news for 2:15" in row.stall_label.text()
    assert "Separating on the processor is slow" in row.stall_label.text()
    assert row.status.text().startswith("Running")
    assert row.report_button.isVisible()
    with qtbot.waitSignal(panel.report_requested) as received:
        click(row.report_button)
    assert received.args == [job]
    dialog = ProblemReportDialog(None, build_job_context(job, clock[0]))
    qtbot.addWidget(dialog)
    context = dialog.diagnostics()["job"]
    assert (context["stage"], context["engine"], context["processor"], context["status"]) == (
        STAGE, "separation", "cpu", "stalled")
    assert context["seconds_without_news"] == 135
    assert str(Path.home()) not in context["log_tail"]
    assert "other.flac" in context["log_tail"]


def test_a_stalled_step_says_why_in_concrete_words_and_keeps_the_report_button(panel, clock, qtbot):
    job = start_separation(panel)
    emit(panel.queue, job, event="phase", step=STAGE, phase="waiting-for-memory",
         detail={"needed_mb": 3000, "free_mb": 1200})
    row = panel.pipeline_view.rows[STAGE]
    clock[0] += STALL_THRESHOLD_SECONDS + 15
    panel.pipeline_view.tick()
    assert row.stall_label.text().endswith(
        "Waiting for 3.0 GB of free graphics memory (1.2 GB free now); another app is using it. "
        "Close what you do not need and it goes on by itself.")
    assert "Some steps go quiet" not in row.stall_label.text()
    assert row.report_button.isVisible()
    with qtbot.waitSignal(panel.report_requested) as received:
        click(row.report_button)
    assert received.args == [job]
    emit(panel.queue, job, event="progress", step=STAGE, done=4, total=14, unit="blocks", rate=None, remaining=None)
    panel.pipeline_view.tick()
    assert not row.stall_label.isVisible() and not row.report_button.isVisible()


@pytest.mark.parametrize("font_scale", [1.0, 1.5])
@pytest.mark.parametrize("language", ["en", "es", "de", "ru", "ja", "ar"])
def test_the_reason_is_shown_in_full_on_its_own_line_inside_the_row(panel, clock, qtbot, language, font_scale):
    app = QApplication.instance()
    original_font = app.font()
    scaled_font = app.font()
    scaled_font.setPointSizeF(original_font.pointSizeF() * font_scale)
    app.setFont(scaled_font)
    install_language(language)
    try:
        job = start_separation(panel)
        emit(panel.queue, job, event="phase", step=STAGE, phase="waiting-for-memory",
             detail={"needed_mb": 3000, "free_mb": 1200})
        row = panel.pipeline_view.rows[STAGE]
        clock[0] += STALL_THRESHOLD_SECONDS + 15
        panel.pipeline_view.tick()
        QApplication.processEvents()
        label = row.stall_label
        assert label.isVisible() and label.wordWrap()
        assert label.height() >= label.heightForWidth(label.width())
        top_left = label.mapTo(row, QPoint(0, 0))
        assert top_left.x() + label.width() <= row.width()
        assert top_left.y() + label.height() <= row.height()
        assert row.report_button.mapTo(row, QPoint(0, 0)).y() >= top_left.y() + label.height()
    finally:
        install_language("en")
        app.setFont(original_font)


def test_news_hides_the_notice_and_the_button_again(panel, clock):
    job = start_separation(panel)
    row = panel.pipeline_view.rows[STAGE]
    clock[0] += STALL_THRESHOLD_SECONDS + 15
    panel.pipeline_view.tick()
    assert row.report_button.isVisible()
    emit(panel.queue, job, event="progress", step=STAGE, done=4, total=14, unit="blocks", rate=None, remaining=None)
    panel.pipeline_view.tick()
    assert "Still working" not in row.status.text()
    assert not row.report_button.isVisible()


def test_a_failed_step_offers_the_button_and_the_report_dialog_shows_what_is_sent(panel, clock, qtbot):
    job = start_separation(panel)
    job_process(panel.queue, job).print_text("Traceback (most recent call last):\nRuntimeError: boom\n")
    job_process(panel.queue, job).end(1)
    panel.pipeline_view.refresh()
    row = panel.pipeline_view.rows[STAGE]
    assert row.status.text().startswith("Failed")
    assert row.report_button.isVisible()
    with qtbot.waitSignal(panel.report_requested) as received:
        click(row.report_button)
    failed = received.args[0]
    assert failed.status == JobStatus.FAILED
    dialog = ProblemReportDialog(None, build_job_context(failed, clock[0]))
    qtbot.addWidget(dialog)
    dialog.show()
    click(dialog.show_diagnostics_button)
    shown = json.loads(dialog.diagnostics_view.toPlainText())
    assert shown["job"]["status"] == "failed"
    assert "RuntimeError: boom" in shown["job"]["log_tail"]
    assert shown["job"]["exit_code"] == 1
    assert "app_version" in shown


def test_the_report_without_a_job_has_no_job_section(qtbot):
    dialog = ProblemReportDialog()
    qtbot.addWidget(dialog)
    assert "job" not in dialog.diagnostics()


def test_the_main_window_opens_the_report_dialog_with_the_job_of_the_row(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.queue.create_process = IdleProcess
    job = enqueue_stage(window.queue, tmp_path / "work", STAGE)
    job.status = JobStatus.FAILED
    job.exit_code = 2
    found: list[ProblemReportDialog] = []

    def capture() -> None:
        dialog = next(widget for widget in QApplication.topLevelWidgets()
                      if isinstance(widget, ProblemReportDialog) and widget.isVisible())
        found.append(dialog)
        dialog.reject()

    QTimer.singleShot(100, capture)
    window.jobs_panel.report_requested.emit(job)
    assert found[0].job_context["stage"] == STAGE
    assert found[0].job_context["exit_code"] == 2
