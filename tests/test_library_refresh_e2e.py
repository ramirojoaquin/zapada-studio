"""The library refreshes on its own when an import finishes: from an empty library, after the first work is imported
(quick mode, local file) its card is there with no manual refresh. The pipeline is simulated: the queue starts no
processes and each job is finished by hand."""
from __future__ import annotations

import json

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QMessageBox

from zapada.app import main_window
from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.works import library
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    monkeypatch.setattr(library, "quick_dir_for", lambda: tmp_path / "quick" / "new-work")
    main = main_window.MainWindow(settings)
    qtbot.addWidget(main)
    main.resize(1400, 900)
    monkeypatch.setattr(main.queue, "_schedule", lambda: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    main.show()
    yield main
    main.work_view.shutdown()


def drive_dialog() -> None:
    dialog = QApplication.activeModalWidget()
    try:
        assert isinstance(dialog, NewWorkDialog)
        QTest.mouseClick(dialog.quick_radio, LEFT, Qt.KeyboardModifier.NoModifier,
                         QPoint(10, dialog.quick_radio.height() // 2))
        QTest.mouseClick(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok), LEFT)
    except BaseException:
        dialog.reject()
        raise


def finish_job(window, job) -> None:
    window.queue._finish(job, JobStatus.DONE, exit_code=0)


def test_the_first_imported_work_shows_its_card_when_the_import_finishes(qtbot, window, monkeypatch):
    view = window.library_view
    window.show_library()
    qtbot.waitUntil(lambda: view.has_scanned, timeout=5000)
    assert view.model.rowCount() == 0

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: ("/music/song.mp3", ""))
    QTimer.singleShot(50, drive_dialog)
    window.start_open_local()
    session = window.tasks.sessions[-1]
    assert view.model.rowCount() == 1 and view.model.is_pending(view.model.visible[0])

    paths = WorkPaths(session.root)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Work", "kind": "audio"}), encoding="utf-8")
    finish_job(window, session.fetch_job)
    while active := [job for job in session.jobs if job.is_active]:
        finish_job(window, active[0])

    qtbot.waitUntil(lambda: view.model.rowCount() == 1 and not view.model.is_pending(view.model.visible[0]),
                    timeout=5000)
    assert view.body.currentIndex() == 0
    assert [entry.title for entry in view.entries] == ["Work"]


def test_a_work_with_only_track_notes_shows_its_transcribed_track_count_on_the_card(qtbot, window, tmp_path):
    root = tmp_path / "quick" / "band"
    paths = WorkPaths(root)
    paths.midi_dir.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Band", "kind": "audio"}), encoding="utf-8")
    for name in ("track-bass", "track-drums", "track-other-trumpet", "track-other-trumpet~1"):
        paths.notes_file(name).write_text("{}", encoding="utf-8")
    window.show_library()
    qtbot.waitUntil(lambda: any(entry.root == root for entry in window.library_view.entries), timeout=5000)
    entry = next(entry for entry in window.library_view.entries if entry.root == root)
    assert (entry.sources, entry.track_count) == ((), 3)
    detail = window.library_view.grid.itemDelegate()._detail(entry, False, None)
    assert detail.endswith("3 transcribed tracks")
