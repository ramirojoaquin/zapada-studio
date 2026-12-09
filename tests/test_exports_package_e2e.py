"""Exportaciones y paquete de obra con clics reales sobre la ventana entera (COMP-20, COMP-30): anotar un instante en el
panel Anotaciones, verlo en la regla del multipista, editarlo con un clic en la regla, exportar el paquete `.zapada` y
el DAWproject con los botones del panel Obra, e importar el paquete en una biblioteca vacía y ver sus anotaciones.

El trabajo `export-work` corre de verdad como subproceso de la cola."""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
from test_mix_ui_e2e import click
from test_multitrack_e2e import (
    band_work,  # noqa: F401
    multitrack,
    open_band_work,
    paint,
    process_pool,  # noqa: F401
)

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.mixer.multitrack_canvas import RULER_BARS_HEIGHT
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_loader
from zapada.app.work import work_view as work_view_module
from zapada.works.annotations import read_annotations_file

LEFT = Qt.MouseButton.LeftButton
JOB_TIMEOUT_MS = 60000


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=10000)
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def answer_annotation_dialog(qtbot, text: str, author: str) -> None:
    """Programa las respuestas al diálogo modal que abrirá el próximo clic: escribe y aprieta Aceptar con el ratón."""
    def fill() -> None:
        dialog = QApplication.activeModalWidget()
        if dialog is None or dialog.objectName() != "AnnotationDialog":
            QTimer.singleShot(50, fill)
            return
        dialog.text_edit.selectAll()
        QTest.keyClicks(dialog.text_edit, text)
        dialog.author_edit.selectAll()
        QTest.keyClicks(dialog.author_edit, author)
        ok = dialog.buttons.button(dialog.buttons.StandardButton.Ok)
        QTest.mouseClick(ok, LEFT, Qt.KeyboardModifier.NoModifier, ok.rect().center())
        assert dialog.result() == QDialog.DialogCode.Accepted

    QTimer.singleShot(50, fill)


def wait_export(qtbot, window, root: Path, timeout: int = JOB_TIMEOUT_MS):
    qtbot.waitUntil(lambda: window.queue.last_job(root, "export-work") is not None, timeout=5000)
    job = window.queue.last_job(root, "export-work")
    qtbot.waitUntil(lambda: not job.is_active, timeout=timeout)
    assert job.status == JobStatus.DONE, (job.label, job.error, job.log[-2000:])


def test_annotate_export_the_package_and_import_it_in_an_empty_library(qtbot, window, band_work, tmp_path,
                                                                         monkeypatch):
    monkeypatch.setenv("ZAPADA_PROJECTS_DIR", str(tmp_path / "library" / "projects"))
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    panel = view.annotations_panel

    # Anotar: el botón Agregar del panel abre el diálogo; Aceptar la guarda y la regla la dibuja.
    view.sidebar.show_page("annotations")
    view.controller.seek(4.0)
    answer_annotation_dialog(qtbot, "Entra el bajo", "Ana")
    click(panel.add_button)
    qtbot.waitUntil(lambda: len(read_annotations_file(view.paths.annotations_file)) == 1, timeout=3000)
    [saved] = read_annotations_file(view.paths.annotations_file)
    assert (saved.text, saved.author, saved.start) == ("Entra el bajo", "Ana", pytest.approx(4.0, abs=0.2))
    assert panel.annotation_list.count() == 1
    assert "Entra el bajo" in panel.annotation_list.item(0).text()

    # La regla del multipista la muestra y un clic sobre ella la abre para editarla.
    canvas = multitrack(window).canvas
    paint(window)
    point = QPointF(canvas.x_of(saved.start), RULER_BARS_HEIGHT - 4.0)
    assert canvas.annotation_at(point) == saved.id
    answer_annotation_dialog(qtbot, "Entra el bajo y el bombo", "Ana")
    QTest.mouseClick(canvas, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(round(point.x()), round(point.y())))
    qtbot.waitUntil(lambda: read_annotations_file(view.paths.annotations_file)[0].text == "Entra el bajo y el bombo",
                    timeout=3000)

    # Exportar el DAWproject y el paquete con los botones del panel Obra.
    view.sidebar.show_page("work")
    daw = tmp_path / "salida" / "banda.dawproject"
    package = tmp_path / "salida" / "banda.zapada"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *args, **kwargs: (str(daw), "")))
    click(view.actions_panel.export_daw_button)
    wait_export(qtbot, window, view.paths.root)
    with zipfile.ZipFile(daw) as archive:
        assert {"project.xml", "metadata.xml"} <= set(archive.namelist())
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *args, **kwargs: (str(package), "")))
    before = len(window.queue.jobs)
    click(view.actions_panel.export_package_button)
    qtbot.waitUntil(lambda: len(window.queue.jobs) > before, timeout=5000)
    wait_export(qtbot, window, view.paths.root)
    with zipfile.ZipFile(package) as archive:
        assert "package.json" in archive.namelist()

    # Importarlo en una biblioteca vacía: la obra aparece y trae su anotación.
    window.show_library()
    imported = tmp_path / "library" / "projects"
    assert not imported.exists()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *args, **kwargs: (str(package), "")))
    click(window.library_view.package_button)
    qtbot.waitUntil(lambda: imported.is_dir() and any(imported.iterdir()), timeout=15000)
    [work_root] = list(imported.iterdir())
    qtbot.waitUntil(lambda: any(entry.root.resolve() == work_root.resolve() for entry in window.library_view.entries),
                    timeout=10000)
    window.open_work(work_root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    window.work_view.sidebar.show_page("annotations")
    imported_panel = window.work_view.annotations_panel
    assert imported_panel.annotation_list.count() == 1
    assert "Entra el bajo y el bombo" in imported_panel.annotation_list.item(0).text()
    work_loader.shutdown_process_pool()
