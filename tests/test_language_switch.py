"""Live language change: the interface is retranslated without restarting and keeps the open work."""
from __future__ import annotations

import os
import runpy
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from PySide6.QtCore import QSettings
from test_background_loading import make_work

from zapada.app.i18n import install_language
from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.work import work_loader


@pytest.fixture(autouse=True)
def isolated_state(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    yield
    install_language("en")
    work_loader.shutdown_process_pool()


def test_changing_language_retranslates_everything_and_keeps_the_work(qtbot, tmp_path):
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


def test_the_saved_language_survives_another_process(tmp_path):
    path = str(tmp_path / "ajustes.ini")
    AppSettings(QSettings(path, QSettings.Format.IniFormat)).language = "es"
    script = ("import sys; from PySide6.QtCore import QSettings; from zapada.app.settings import AppSettings;"
              "print(AppSettings(QSettings(sys.argv[1], QSettings.Format.IniFormat)).language)")
    source = Path(__file__).resolve().parents[1] / "src"
    other_process = subprocess.run(
        [sys.executable, "-c", script, path], capture_output=True, text=True, check=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(source)})
    assert other_process.stdout.strip() == "es"


def test_the_entry_point_does_not_open_another_window_in_a_pool_process():
    entry = Path(__file__).resolve().parents[1] / "src" / "zapada" / "app" / "__main__.py"
    with mock.patch("zapada.app.main_window.run") as run:
        runpy.run_path(str(entry), run_name="__mp_main__")
    run.assert_not_called()
