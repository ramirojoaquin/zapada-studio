"""Where the file dialogs start: the last folder used for each kind, else the system folder of that kind."""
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
from zapada.app.dialogs import file_folders
from zapada.app.dialogs.file_folders import FileKind, ask_open_file, ask_save_file, remember_folder, start_folder
from zapada.app.settings import AppSettings
from zapada.app.work import work_view as work_view_module  # noqa: F401

StandardLocation = QStandardPaths.StandardLocation


@pytest.fixture
def standard_folders(tmp_path, monkeypatch):
    folders = {StandardLocation.MoviesLocation: tmp_path / "Videos", StandardLocation.MusicLocation: tmp_path / "Music",
               StandardLocation.DocumentsLocation: tmp_path / "Documents"}
    monkeypatch.setattr(QStandardPaths, "standardLocations",
                        staticmethod(lambda location: [str(folders[location])] if location in folders else []))
    return folders


@pytest.fixture
def settings(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


@pytest.mark.parametrize(("kind", "location"), [
    (FileKind.MEDIA, StandardLocation.MoviesLocation), (FileKind.VIDEO_EXPORT, StandardLocation.MoviesLocation),
    (FileKind.AUDIO_EXPORT, StandardLocation.MusicLocation), (FileKind.MIDI, StandardLocation.MusicLocation),
    (FileKind.SCORE, StandardLocation.DocumentsLocation), (FileKind.DOCUMENT, StandardLocation.DocumentsLocation)])
def test_a_kind_without_memory_starts_in_its_system_folder(settings, standard_folders, kind, location):
    assert start_folder(settings, kind) == standard_folders[location]


def test_a_remembered_folder_wins_and_is_kept_per_kind(settings, standard_folders, tmp_path):
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    remember_folder(settings, FileKind.SCORE, chosen)
    assert start_folder(settings, FileKind.SCORE) == chosen
    assert start_folder(settings, FileKind.MIDI) == standard_folders[StandardLocation.MusicLocation]


def test_a_remembered_folder_that_no_longer_exists_falls_back(settings, standard_folders, tmp_path):
    remember_folder(settings, FileKind.MEDIA, tmp_path / "gone")
    assert start_folder(settings, FileKind.MEDIA) == standard_folders[StandardLocation.MoviesLocation]


def test_the_kinds_have_distinct_keys():
    assert len({kind.key for kind in FileKind}) == len(FileKind)


def test_opening_and_saving_remember_the_folder_of_the_chosen_file(qtbot, settings, standard_folders, tmp_path,
                                                                   monkeypatch):
    seen: list[str] = []
    target = tmp_path / "picked" / "song.mid"

    def pick(*arguments):
        seen.append(arguments[2])
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(pick))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(pick))
    assert ask_open_file(None, settings, FileKind.MIDI, "Open", "MIDI (*.mid)") == target
    assert ask_save_file(None, settings, FileKind.MIDI, "Save", "song.mid", "MIDI (*.mid)") == target
    assert seen[0] == str(standard_folders[StandardLocation.MusicLocation])
    assert seen[1] == str(standard_folders[StandardLocation.MusicLocation] / "song.mid")
    target.parent.mkdir()
    assert ask_open_file(None, settings, FileKind.MIDI, "Open", "MIDI (*.mid)") == target
    assert start_folder(settings, FileKind.MIDI) == target.parent
    ask_save_file(None, settings, FileKind.MIDI, "Save", "song.mid", "MIDI (*.mid)")
    assert seen[-1] == str(target.parent / "song.mid")


def test_cancelling_remembers_nothing(settings, standard_folders, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *arguments: ("", "")))
    assert ask_open_file(None, settings, FileKind.SCORE, "Open", "") is None
    assert settings.last_folder(FileKind.SCORE.key) == ""


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "window.ini"), QSettings.Format.IniFormat))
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


def test_the_open_local_file_dialog_starts_where_the_last_media_was_opened(qtbot, window, standard_folders, tmp_path,
                                                                           monkeypatch):
    opened = tmp_path / "ripped"
    opened.mkdir()
    starts: list[str] = []

    def pick(*arguments):
        starts.append(arguments[2])
        return str(opened / "song.mp3"), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(pick))
    monkeypatch.setattr(window, "_ask_new_work", lambda **_keywords: None)
    window.start_open_local()
    window.start_open_local()
    assert starts == [str(standard_folders[StandardLocation.MoviesLocation]), str(opened)]


@pytest.mark.usefixtures("process_pool")
def test_clicking_export_midi_suggests_the_last_folder_used_for_midi(qtbot, window, band_work, standard_folders,
                                                                     tmp_path, monkeypatch):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    view.sidebar.show_page("work")
    exported = tmp_path / "exports"
    exported.mkdir()
    suggested: list[str] = []

    def record(*arguments, **keywords):
        suggested.append(arguments[2])
        return str(exported / "parts.mid"), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(record))
    monkeypatch.setattr(view.queue, "enqueue", lambda *arguments, **keywords: None)
    click(view.actions_panel.export_midi_button)
    click(view.midi_export_dialog.export_button)
    click(view.actions_panel.export_midi_button)
    click(view.midi_export_dialog.export_button)
    assert Path(suggested[0]).parent == standard_folders[StandardLocation.MusicLocation]
    assert Path(suggested[1]).parent == exported
    assert file_folders.start_folder(window.settings, FileKind.MIDI) == exported
