"""Exports and work package with real clicks on the whole window (COMP-20, COMP-30): annotate an instant in the
Annotations panel, see it in the multitrack ruler, edit it with a click on the ruler, export the `.zapada` package and
the DAWproject with the Work panel buttons, and import the package into an empty library and see its annotations.

The `export-work` job really runs as a subprocess of the queue."""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
from test_mix_ui_e2e import click
from test_multitrack_e2e import band_work, multitrack, open_band_work, paint  # noqa: F401

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.mixer.multitrack_canvas import RULER_BARS_HEIGHT
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_loader
from zapada.app.work import work_view as work_view_module
from zapada.works.annotations import read_annotations_file

pytestmark = pytest.mark.usefixtures("process_pool")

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
    """Schedules the answers to the modal dialog that the next click will open: types and presses Accept with the
    mouse."""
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
    return job


def test_annotate_export_the_package_and_import_it_in_an_empty_library(qtbot, window, band_work, tmp_path,
                                                                         monkeypatch):
    monkeypatch.setenv("ZAPADA_PROJECTS_DIR", str(tmp_path / "library" / "projects"))
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    panel = view.annotations_panel

    # Annotate: the panel's Add button opens the dialog; Accept saves it and the ruler draws it.
    view.sidebar.show_page("annotations")
    view.controller.seek(4.0)
    answer_annotation_dialog(qtbot, "Entra el bajo", "Ana")
    click(panel.add_button)
    qtbot.waitUntil(lambda: len(read_annotations_file(view.paths.annotations_file)) == 1, timeout=3000)
    [saved] = read_annotations_file(view.paths.annotations_file)
    assert (saved.text, saved.author, saved.start) == ("Entra el bajo", "Ana", pytest.approx(4.0, abs=0.2))
    assert panel.annotation_list.count() == 1
    assert "Entra el bajo" in panel.annotation_list.item(0).text()

    # The multitrack ruler shows it and a click on it opens it for editing.
    canvas = multitrack(window).canvas
    paint(window)
    point = QPointF(canvas.x_of(saved.start), RULER_BARS_HEIGHT - 4.0)
    assert canvas.annotation_at(point) == saved.id
    answer_annotation_dialog(qtbot, "Entra el bajo y el bombo", "Ana")
    QTest.mouseClick(canvas, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(round(point.x()), round(point.y())))
    qtbot.waitUntil(lambda: read_annotations_file(view.paths.annotations_file)[0].text == "Entra el bajo y el bombo",
                    timeout=3000)

    # Export the DAWproject and the package with the Work panel buttons.
    view.sidebar.show_page("work")
    daw = tmp_path / "salida" / "banda.dawproject"
    package = tmp_path / "salida" / "banda.zapada"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *args, **kwargs: (str(daw), "")))
    click(view.actions_panel.export_daw_button)
    job = wait_export(qtbot, window, view.paths.root)
    assert daw.is_file(), (job.arguments, job.log[-2000:])
    with zipfile.ZipFile(daw) as archive:
        assert {"project.xml", "metadata.xml"} <= set(archive.namelist())
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *args, **kwargs: (str(package), "")))
    before = len(window.queue.jobs)
    click(view.actions_panel.export_package_button)
    qtbot.waitUntil(lambda: len(window.queue.jobs) > before, timeout=5000)
    wait_export(qtbot, window, view.paths.root)
    with zipfile.ZipFile(package) as archive:
        assert "package.json" in archive.namelist()

    # Import it into an empty library: the work appears and brings its annotation.
    window.show_library()
    imported = tmp_path / "library" / "projects"
    assert not imported.exists()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *args, **kwargs: (str(package), "")))
    click(window.library_view.package_button)
    qtbot.waitUntil(lambda: not window.package_import_task.is_running, timeout=15000)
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
