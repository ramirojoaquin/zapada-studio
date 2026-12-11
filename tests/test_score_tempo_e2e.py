"""Tempo, quality report and optical reading notice of the score works, with real clicks on the window."""
import json
import subprocess
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QDoubleSpinBox, QInputDialog, QLabel

from zapada.app import main_window
from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.runtime import engines
from zapada.score.score_report import read_report, report_path, write_report
from zapada.works.work import WorkPaths

needs_engine = pytest.mark.skipif(not engines.ENGINES["omr"].is_available(),
                                  reason="needs the omr extra (uv sync --extra engines)")

NOTES = "".join("<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>"
                for _ in range(4))
MUSICXML = ('<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1">'
            '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
            '<part id="P1"><measure number="1"><attributes><divisions>1</divisions>'
            f'<time><beats>4</beats><beat-type>4</beat-type></time></attributes>{NOTES}</measure></part></score-partwise>')
DEFAULT_TEMPO = {"bpm": 120.0, "source": "default"}


def make_score_work(base: Path, report: dict | None = None) -> Path:
    root = base / "partitura"
    paths = WorkPaths(root)
    (root / "Video").mkdir(parents=True)
    paths.score_dir.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Partitura", "duration": 10.0, "kind": "score",
                                           "created": "2026-01-01T00:00:00+00:00", "source_url": "file:///a.png"}))
    musicxml = paths.score_dir / "omr.musicxml"
    musicxml.write_text(MUSICXML)
    if report is not None:
        write_report(report_path(musicxml), report)
    return root


def read_work_report(root: Path) -> dict:
    return read_report(report_path(WorkPaths(root).score_dir / "omr.musicxml"))


def run_engine_set_tempo(root: Path, bpm: str) -> None:
    """What the `set-tempo` job does in the engine (rewrites the MIDI and the report); the audio is not rendered."""
    invocation = engines.omr_invocation("set_tempo", [str(root), bpm])
    subprocess.run(invocation.command, env=invocation.environment, check=True, capture_output=True,
                   stdin=subprocess.DEVNULL, timeout=90)


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    window.resize(1400, 900)
    window.show()
    return window


def answer_tempo_dialog(value: str | None, button: QDialogButtonBox.StandardButton) -> None:
    """With the modal dialog open, types the value in its field and presses the button with a real click."""
    def act() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, QInputDialog)
        if value is not None:
            spin = dialog.findChild(QDoubleSpinBox)
            spin.selectAll()
            QTest.keyClicks(spin, value)
        QTest.mouseClick(dialog.findChild(QDialogButtonBox).button(button), Qt.MouseButton.LeftButton)

    QTimer.singleShot(100, act)


def open_work_panel(qtbot, window) -> None:
    """Opens the Work page of the sidebar with a click on its button."""
    QTest.mouseClick(window.work_view.sidebar._buttons["work"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(window.work_view.actions_panel.isVisible)


def click_tempo(window) -> None:
    QTest.mouseClick(window.work_view.actions_panel.tempo_button, Qt.MouseButton.LeftButton)


def expand_import_row(qtbot, window):
    if window.jobs_dock.isHidden():
        QTest.mouseClick(window.header.jobs_button, Qt.MouseButton.LeftButton)
    row = window.jobs_panel.pipeline_view.rows["import-score"]
    if not row.is_expanded:
        QTest.mouseClick(row.chevron, Qt.MouseButton.LeftButton)
    return row


def test_the_tempo_control_shows_in_a_score_work(qtbot, window, tmp_path):
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": None}))
    open_work_panel(qtbot, window)
    assert window.work_view.actions_panel.tempo_button.isVisible()


@needs_engine
def test_accepting_the_tempo_queues_the_change_and_the_engine_makes_it_manual(qtbot, window, tmp_path):
    root = make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": {"notes_cut": 1}})
    window.open_work(root)
    open_work_panel(qtbot, window)
    answer_tempo_dialog("90", QDialogButtonBox.StandardButton.Ok)
    click_tempo(window)
    session = window.tasks.sessions[-1]
    job = session.jobs[0]
    assert job.arguments == ["set-tempo", str(root), "90"] and job.status == JobStatus.QUEUED
    assert window.tasks.dialogs[session].isVisible()
    run_engine_set_tempo(root, job.arguments[2])
    window.queue._finish(job, JobStatus.DONE, exit_code=0)
    assert session.has_finished and session not in window.tasks.dialogs
    report = read_work_report(root)
    assert report["tempo"] == {"bpm": 90.0, "source": "manual"} and report["repair"] == {"notes_cut": 1}


def test_cancelling_the_tempo_queues_nothing_and_keeps_the_report(qtbot, window, tmp_path):
    root = make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": None})
    window.open_work(root)
    open_work_panel(qtbot, window)
    answer_tempo_dialog("90", QDialogButtonBox.StandardButton.Cancel)
    click_tempo(window)
    assert window.tasks.sessions == [] and window.queue.jobs == []
    assert read_work_report(root)["tempo"] == DEFAULT_TEMPO


def test_accepting_the_same_tempo_queues_nothing(qtbot, window, tmp_path):
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": None}))
    open_work_panel(qtbot, window)
    answer_tempo_dialog(None, QDialogButtonBox.StandardButton.Ok)
    click_tempo(window)
    assert window.tasks.sessions == []


def test_the_step_detail_warns_if_notes_were_cut(qtbot, window, tmp_path):
    repair = {"measures_repaired": 3, "tuplets_inferred": 2, "notes_cut": 4}
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": repair}))
    label = expand_import_row(qtbot, window).quality_label
    assert label.isVisible()
    assert "3 measures repaired, 2 tuplets inferred, 4 notes cut" in label.text()
    assert "check the score" in label.text()


def test_the_detail_has_no_warning_if_no_notes_were_cut(qtbot, window, tmp_path):
    repair = {"measures_repaired": 3, "tuplets_inferred": 2, "notes_cut": 0}
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": repair}))
    label = expand_import_row(qtbot, window).quality_label
    assert label.isVisible() and "check the score" not in label.text()


def test_the_detail_hides_the_report_for_a_digital_score(qtbot, window, tmp_path):
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": None}))
    assert not expand_import_row(qtbot, window).quality_label.isVisible()


@pytest.mark.parametrize("is_url, has_hint", [(False, True), (True, False)])
def test_the_new_work_dialog_warns_about_optical_reading_only_with_a_file(qtbot, is_url, has_hint):
    dialog = NewWorkDialog("https://example.com/v" if is_url else "/tmp/a.png", is_url=is_url)
    qtbot.addWidget(dialog)
    dialog.show()
    hints = [label for label in dialog.findChildren(QLabel) if "read optically" in label.text()]
    assert bool(hints) == has_hint and all(label.isVisible() for label in hints)
