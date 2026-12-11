"""Importing a work package does not freeze the window: it is unzipped on a background thread while a fixed notice
says it is in progress, and when it finishes the work appears in the library."""
from __future__ import annotations

import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox
from sample_work import make_sample_work
from test_mix_ui_e2e import click

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.errors import CodedError
from zapada.works.package import PackageError, export_package, import_package

pytestmark = pytest.mark.usefixtures("english")


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    window.show_library()
    yield window
    window.work_view.shutdown()


def choose_package(monkeypatch, package: Path) -> None:
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *args, **kwargs: (str(package), "")))


def test_the_window_stays_responsive_while_a_slow_package_imports(qtbot, window, tmp_path, monkeypatch):
    library = tmp_path / "library"
    monkeypatch.setenv("ZAPADA_PROJECTS_DIR", str(library))
    original = make_sample_work(tmp_path / "source" / "Obra lenta")
    package = tmp_path / "lenta.zapada"
    export_package(original.root, package)
    gate = threading.Event()
    worker_threads: list[threading.Thread] = []

    def slow_import(source: Path):
        worker_threads.append(threading.current_thread())
        assert gate.wait(timeout=20)
        return import_package(source)

    monkeypatch.setattr(main_window, "import_package", slow_import)
    choose_package(monkeypatch, package)
    ticks = []
    timer = QTimer(window)
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start(10)

    click(window.library_view.package_button)

    qtbot.waitUntil(lambda: bool(worker_threads), timeout=5000)
    assert worker_threads[0] is not threading.main_thread()
    assert window.package_import_task.is_running
    toasts = window.toasts.toasts()
    assert len(toasts) == 1
    assert any("Importing the package" in label.text() for label in toasts[0].findChildren(QLabel))
    # The interface keeps handling events while the import is held in its thread: the timer keeps firing. Counted by
    # ticks and not by wall time, which a loaded runner stretches.
    before = len(ticks)
    try:
        qtbot.waitUntil(lambda: len(ticks) >= before + 5, timeout=10000)
        assert window.package_import_task.is_running and not gate.is_set()
        assert not any(entry.root.parent == library for entry in window.library_view.entries)
    finally:
        # Released even when a check fails: a held import would end in the teardown of another test.
        gate.set()
    qtbot.waitUntil(lambda: not window.package_import_task.is_running, timeout=15000)
    timer.stop()
    qtbot.waitUntil(lambda: any(entry.root.resolve() == (library / "Obra de prueba").resolve()
                                for entry in window.library_view.entries), timeout=10000)
    qtbot.waitUntil(lambda: not any("Importing the package" in label.text() for toast in window.toasts.toasts()
                                    for label in toast.findChildren(QLabel)), timeout=3000)
    assert (library / "Obra de prueba").is_dir()


def test_a_broken_package_reports_its_coded_error_without_blocking(qtbot, window, tmp_path, monkeypatch):
    broken = tmp_path / "roto.zapada"
    broken.write_bytes(b"no es un zip")
    choose_package(monkeypatch, broken)
    shown: list[str] = []

    def record_warning(_parent, _title, text, *args, **kwargs):
        shown.append(text)
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "warning", staticmethod(record_warning))
    click(window.library_view.package_button)
    qtbot.waitUntil(lambda: bool(shown), timeout=10000)
    assert "not a valid Zapada package" in shown[0]
    assert not window.package_import_task.is_running
    assert not window.toasts.toasts()
    assert isinstance(PackageError("package-unreadable", "x", path="y"), CodedError)
    assert QApplication.activeModalWidget() is None
