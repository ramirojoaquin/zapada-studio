"""Cambio de idioma en vivo: la interfaz se retraduce sin reiniciar y conserva la obra abierta."""
from __future__ import annotations

import runpy
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from PySide6.QtCore import QSettings

from piano_lab.app import work_loader
from piano_lab.app.i18n import install_language
from piano_lab.app.main_window import MainWindow
from piano_lab.app.settings import AppSettings
from test_background_loading import make_work


@pytest.fixture(autouse=True)
def isolated_state(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    yield
    install_language("en")
    work_loader.shutdown_process_pool()


def test_cambiar_idioma_retraduce_todo_y_conserva_la_obra(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.open_work(make_work(tmp_path / "obra", note_count=12))
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running and bool(window.work_view.roll.layers),
                    timeout=15000)
    layers_before = len(window.work_view.roll.layers)
    play_button = window.work_view.transport.play_button
    english_tip = play_button.toolTip()
    english_status = window.work_view.statistics_bar.primary.total.label.text()
    assert "notes" in english_status

    assert install_language("es")
    assert play_button.toolTip() != english_tip
    assert "notas" in window.work_view.statistics_bar.primary.total.label.text()
    assert len(window.work_view.roll.layers) == layers_before
    assert window.work_view.paths is not None

    assert install_language("en")
    assert play_button.toolTip() == english_tip
    assert window.work_view.statistics_bar.primary.total.label.text() == english_status
    assert len(window.work_view.roll.layers) == layers_before
    window.work_view.shutdown()


def test_el_idioma_guardado_sobrevive_a_otro_proceso(tmp_path):
    path = str(tmp_path / "ajustes.ini")
    AppSettings(QSettings(path, QSettings.Format.IniFormat)).language = "es"
    script = ("import sys; from PySide6.QtCore import QSettings; from piano_lab.app.settings import AppSettings;"
              "print(AppSettings(QSettings(sys.argv[1], QSettings.Format.IniFormat)).language)")
    source = Path(__file__).resolve().parents[1] / "src"
    other_process = subprocess.run(
        [sys.executable, "-c", script, path], capture_output=True, text=True, check=True,
        env={"QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(source)})
    assert other_process.stdout.strip() == "es"


def test_el_punto_de_entrada_no_abre_otra_ventana_en_un_proceso_del_pool():
    entry = Path(__file__).resolve().parents[1] / "src" / "piano_lab" / "app" / "__main__.py"
    with mock.patch("piano_lab.app.main_window.run") as run:
        runpy.run_path(str(entry), run_name="__mp_main__")
    run.assert_not_called()
