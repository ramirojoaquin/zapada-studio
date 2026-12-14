"""The folder an export dialog suggests is the operating system's standard folder for that kind of file."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, QStandardPaths
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog
from test_exports_package_e2e import english, wait_export  # noqa: F401
from test_mix_ui_e2e import click
from test_multitrack_e2e import band_work, open_band_work  # noqa: F401

from zapada.app import main_window
from zapada.app.dialogs import export_common
from zapada.app.dialogs.audio_export_dialog import AudioExportContext
from zapada.app.dialogs.export_dialog import default_output
from zapada.app.settings import AppSettings
from zapada.app.work import work_view as work_view_module  # noqa: F401

StandardLocation = QStandardPaths.StandardLocation


@pytest.fixture
def standard_folders(tmp_path, monkeypatch):
    """The system reports a distinct folder for each location (as with a localized or relocated user folder)."""
    folders = {StandardLocation.MoviesLocation: tmp_path / "Peliculas",
               StandardLocation.MusicLocation: tmp_path / "Musica",
               StandardLocation.DocumentsLocation: tmp_path / "Documentos"}
    monkeypatch.setattr(QStandardPaths, "standardLocations",
                        staticmethod(lambda location: [str(folders[location])] if location in folders else []))
    return folders


def test_each_kind_of_file_starts_in_its_standard_folder(standard_folders):
    assert export_common.videos_folder() == standard_folders[StandardLocation.MoviesLocation]
    assert export_common.music_folder() == standard_folders[StandardLocation.MusicLocation]
    assert export_common.documents_folder() == standard_folders[StandardLocation.DocumentsLocation]


def test_the_home_folder_is_used_only_when_the_system_reports_none(monkeypatch):
    monkeypatch.setattr(QStandardPaths, "standardLocations", staticmethod(lambda location: []))
    assert export_common.videos_folder() == Path.home()
    assert export_common.documents_folder() == Path.home()


def test_the_default_video_and_audio_folders_follow_the_system(standard_folders):
    assert default_output("Song").parent == standard_folders[StandardLocation.MoviesLocation]
    context = AudioExportContext.__dataclass_fields__["output_folder"].default_factory()
    assert context == standard_folders[StandardLocation.MusicLocation]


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


@pytest.mark.usefixtures("process_pool")
def test_clicking_export_package_and_export_midi_suggest_the_standard_folders(qtbot, window, band_work,
                                                                              standard_folders, monkeypatch):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    view.sidebar.show_page("work")
    suggested: list[str] = []

    def record(*arguments, **keywords):
        suggested.append(arguments[2])
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(record))
    click(view.actions_panel.export_package_button)
    click(view.actions_panel.export_midi_button)
    click(view.midi_export_dialog.export_button)
    assert len(suggested) == 2
    assert Path(suggested[0]).parent == standard_folders[StandardLocation.DocumentsLocation]
    assert Path(suggested[0]).suffix == ".zapada"
    assert Path(suggested[1]).parent == standard_folders[StandardLocation.MusicLocation]
    assert Path(suggested[1]).suffix == ".mid"
