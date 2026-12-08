"""Tempo, informe de calidad y aviso de lectura óptica de las obras de partitura, con clics reales en la ventana."""
import json
import subprocess
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QDoubleSpinBox, QInputDialog, QLabel

from zapada import engines
from zapada.app import main_window
from zapada.app.jobs import JobStatus
from zapada.app.library_view import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.score_report import read_report, report_path, write_report
from zapada.work import WorkPaths

ROOT = Path(__file__).resolve().parent.parent
ENGINE_PYTHON = ROOT / "engines" / "omr" / ".venv" / "bin" / "python"
needs_engine = pytest.mark.skipif(not ENGINE_PYTHON.is_file(), reason="hace falta el entorno de engines/omr")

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
    """Lo que hace el trabajo `set-tempo` en el motor (reescribe el MIDI y el informe); el audio no se renderiza."""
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
    """Con el diálogo modal abierto, escribe el valor en su campo y pulsa el botón con un clic real."""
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
    """Abre la página Trabajo de la barra lateral con un clic en su botón."""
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


def test_el_control_de_tempo_aparece_en_una_obra_de_partitura(qtbot, window, tmp_path):
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": None}))
    open_work_panel(qtbot, window)
    assert window.work_view.actions_panel.tempo_button.isVisible()


@needs_engine
def test_aceptar_el_tempo_encola_el_cambio_y_el_motor_lo_deja_manual(qtbot, window, tmp_path):
    root = make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": {"notes_cut": 1}})
    window.open_work(root)
    open_work_panel(qtbot, window)
    answer_tempo_dialog("90", QDialogButtonBox.StandardButton.Ok)
    click_tempo(window)
    session = window.task_sessions[-1]
    job = session.jobs[0]
    assert job.arguments == ["set-tempo", str(root), "90"] and job.status == JobStatus.QUEUED
    assert window.task_dialogs[session].isVisible()
    run_engine_set_tempo(root, job.arguments[2])
    window.queue._finish(job, JobStatus.DONE, exit_code=0)
    assert session.has_finished and not window.task_dialogs[session].isVisible()
    report = read_work_report(root)
    assert report["tempo"] == {"bpm": 90.0, "source": "manual"} and report["repair"] == {"notes_cut": 1}


def test_cancelar_el_tempo_no_encola_nada_ni_cambia_el_informe(qtbot, window, tmp_path):
    root = make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": None})
    window.open_work(root)
    open_work_panel(qtbot, window)
    answer_tempo_dialog("90", QDialogButtonBox.StandardButton.Cancel)
    click_tempo(window)
    assert window.task_sessions == [] and window.queue.jobs == []
    assert read_work_report(root)["tempo"] == DEFAULT_TEMPO


def test_aceptar_el_mismo_tempo_no_encola_nada(qtbot, window, tmp_path):
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": None}))
    open_work_panel(qtbot, window)
    answer_tempo_dialog(None, QDialogButtonBox.StandardButton.Ok)
    click_tempo(window)
    assert window.task_sessions == []


def test_el_detalle_del_paso_avisa_si_se_cortaron_notas(qtbot, window, tmp_path):
    repair = {"measures_repaired": 3, "tuplets_inferred": 2, "notes_cut": 4}
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": repair}))
    label = expand_import_row(qtbot, window).quality_label
    assert label.isVisible()
    assert "3 measures repaired, 2 tuplets inferred, 4 notes cut" in label.text()
    assert "check the score" in label.text()


def test_el_detalle_no_trae_aviso_si_no_se_cortaron_notas(qtbot, window, tmp_path):
    repair = {"measures_repaired": 3, "tuplets_inferred": 2, "notes_cut": 0}
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": repair}))
    label = expand_import_row(qtbot, window).quality_label
    assert label.isVisible() and "check the score" not in label.text()


def test_el_detalle_oculta_el_informe_en_una_partitura_digital(qtbot, window, tmp_path):
    window.open_work(make_score_work(tmp_path, {"tempo": DEFAULT_TEMPO, "repair": None}))
    assert not expand_import_row(qtbot, window).quality_label.isVisible()


@pytest.mark.parametrize("is_url, has_hint", [(False, True), (True, False)])
def test_el_dialogo_de_obra_nueva_avisa_de_la_lectura_optica_solo_con_un_archivo(qtbot, is_url, has_hint):
    dialog = NewWorkDialog("https://example.com/v" if is_url else "/tmp/a.png", is_url=is_url)
    qtbot.addWidget(dialog)
    dialog.show()
    hints = [label for label in dialog.findChildren(QLabel) if "read optically" in label.text()]
    assert bool(hints) == has_hint and all(label.isVisible() for label in hints)
