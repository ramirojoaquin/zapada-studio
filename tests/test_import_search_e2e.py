"""YouTube search and the import of one song with real clicks on the new work dialog. The searcher and the thumbnails
are fakes with recorded yt-dlp outputs (no network) and the job queue starts no processes."""
from __future__ import annotations

import functools
import io
import json
import shutil
from pathlib import Path

import pytest
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QBuffer, QIODevice, QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox
from ui_clicks import click

from zapada.app import main_window
from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.work.work_view import WorkView
from zapada.progress import ProgressReporter
from zapada.works import fetch, library, media_listing
from zapada.works.media import MediaKind
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

LEFT = Qt.MouseButton.LeftButton
FIXTURES = Path(__file__).parent / "fixtures" / "ytdlp"


def make_png() -> bytes:
    image = QImage(32, 18, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.darkCyan)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


PNG = make_png()


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    folders = iter(range(1, 100))
    monkeypatch.setattr(library, "quick_dir_for", lambda: tmp_path / "quick" / f"new-work-{next(folders)}")
    main = main_window.MainWindow(settings)
    qtbot.addWidget(main)
    main.resize(1600, 1000)
    monkeypatch.setattr(main.queue, "_schedule", lambda: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    main.show()
    main.jobs_dock.show()
    yield main
    main.work_view.shutdown()


@pytest.fixture
def fake_site(monkeypatch):
    """The search and the thumbnails come from the recordings; it saves what was asked."""
    calls: dict[str, list] = {"search": [], "thumbnails": []}

    def search(query, limit=10, run=None):
        calls["search"].append(query)
        text = (FIXTURES / "search-bach.jsonl").read_text(encoding="utf-8")
        return media_listing.parse_search_output(text)

    def download(url):
        calls["thumbnails"].append(url)
        return PNG

    monkeypatch.setattr(media_listing, "search_videos", search)
    monkeypatch.setattr(media_listing, "download_thumbnail_bytes", download)
    return calls


def click_radio(radio) -> None:
    QTest.mouseClick(radio, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(10, radio.height() // 2))


def choose_result(dialog: NewWorkDialog, row: int) -> None:
    """Chooses a result with a click on its row."""
    results = dialog.search_panel.results
    rect = results.visualItemRect(results.item(row))
    QTest.mouseClick(results.viewport(), LEFT, Qt.KeyboardModifier.NoModifier, rect.center())


def drive_dialog(window, qtbot, steps) -> None:
    """Opens the new work dialog from the action, runs `steps(dialog)` with real clicks and accepts."""
    def drive() -> None:
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, NewWorkDialog)
            steps(dialog)
            QTest.mouseClick(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok), LEFT)
        except BaseException:
            dialog.reject()
            raise

    QTimer.singleShot(50, drive)
    window.start_new_from_url()


def search_and_wait(dialog: NewWorkDialog, qtbot, text: str) -> None:
    panel = dialog.search_panel
    QTest.keyClicks(panel.search_edit, text)
    click(panel.search_button)
    qtbot.waitUntil(lambda: panel.results.count() > 0, timeout=5000)


def test_the_dialog_shows_the_rights_notice_and_the_search_results_with_their_details(qtbot, window, fake_site):
    dialog = NewWorkDialog("", True)
    qtbot.addWidget(dialog)
    dialog.show()
    assert "responsible for having the rights" in dialog.search_panel.rights_label.text()
    search_and_wait(dialog, qtbot, "bach prelude")
    assert fake_site["search"] == ["bach prelude"]
    first = dialog.search_panel.results.item(0).text()
    assert "J.S. Bach - Prelude in C Major" in first
    assert "Example channel" in first
    assert "2:45" in first
    qtbot.waitUntil(lambda: not dialog.search_panel.results.item(0).icon().isNull(), timeout=5000)
    assert len(fake_site["thumbnails"]) == 3


def test_search_choose_and_create_starts_one_import_for_the_chosen_result(qtbot, window, fake_site):
    def steps(dialog):
        search_and_wait(dialog, qtbot, "bach")
        choose_result(dialog, 1)
        assert dialog.search_panel.chosen_entry().title == "Prelude No. 1 in C Major - J.S.Bach - BWV 846"

    drive_dialog(window, qtbot, steps)
    assert len(window.tasks.sessions) == 1
    session = window.tasks.sessions[0]
    assert session.request.source == "https://www.youtube.com/watch?v=def456UVW_1"
    assert session.request.name == "Prelude No. 1 in C Major - J.S.Bach - BWV 846"
    assert session.fetch_job.arguments[:2] == ["fetch", session.request.source]
    assert session.fetch_job.arguments[session.fetch_job.arguments.index("--title") + 1] == session.request.name
    assert window.tasks.dialogs[session].isVisible()


def test_choosing_another_result_replaces_the_choice_and_the_typed_name_wins(qtbot, window, fake_site):
    dialog = NewWorkDialog("", True)
    qtbot.addWidget(dialog)
    dialog.show()
    search_and_wait(dialog, qtbot, "bach")
    assert not dialog.ok_button.isEnabled()
    choose_result(dialog, 0)
    choose_result(dialog, 2)
    assert dialog.ok_button.isEnabled()
    dialog.name_edit.setText("Mi preludio")
    request = dialog.request()
    assert request.source == "https://www.youtube.com/watch?v=ghi789RST_2"
    assert request.name == "Mi preludio"


def test_a_pasted_playlist_link_gets_the_single_song_message_and_imports_nothing(qtbot, window, monkeypatch):
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: messages.append(text))

    def steps(dialog):
        dialog.source_edit.setText("https://www.youtube.com/playlist?list=PLabc")

    drive_dialog(window, qtbot, steps)
    assert messages == ["Only one song at a time can be imported. Paste the link of a single song, not of a "
                        "playlist, an album or an artist."]
    assert window.tasks.sessions == []


def test_a_video_link_that_carries_a_list_imports_only_that_video(qtbot, window):
    source = "https://www.youtube.com/watch?v=abc123XYZ_0&list=PLabc"

    def steps(dialog):
        dialog.source_edit.setText(source)

    drive_dialog(window, qtbot, steps)
    session = window.tasks.sessions[0]
    assert session.fetch_job.arguments[:2] == ["fetch", source]


def test_the_palette_actions_exist_and_the_search_one_opens_the_dialog_on_the_search_box(qtbot, window, fake_site):
    assert "search_youtube" in window.actions_by_id
    seen = {}

    def inspect() -> None:
        dialog = QApplication.activeModalWidget()
        search_edit = dialog.search_panel.search_edit
        seen["focus"] = search_edit.hasFocus() or dialog.focusWidget() is search_edit
        dialog.reject()

    QTimer.singleShot(50, inspect)
    window.actions_by_id["search_youtube"].trigger()
    assert seen["focus"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_cover_and_artist_from_an_audio_source_without_video_show_on_the_library_card(
        qtbot, window, monkeypatch, tmp_path):
    root = tmp_path / "quick" / "soundcloud"
    paths = WorkPaths(root)
    paths.video_dir.mkdir(parents=True)
    info_file = fetch.info_file_for(paths)
    info_file.write_text((FIXTURES / "info-soundcloud.json").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(fetch, "download_thumbnail_bytes", lambda url: PNG)
    identity = fetch.identity_from_metadata("https://soundcloud.com/artist-example/work-example", json.loads(
        info_file.read_text(encoding="utf-8")), None)
    paths.transcription_dir.mkdir(parents=True)
    paths.work_file.write_text(json.dumps(fetch.build_work_document(
        identity["id"], identity["title"], identity["source_url"], identity["uploader"],
        {"duration": 120.0, "fps": 0, "width": 0, "height": 0}, None, kind=MediaKind.AUDIO,
        artist=identity["artist"])), encoding="utf-8")
    fetch.make_site_thumbnail(info_file, library.thumbnail_file(paths), False, ProgressReporter(io.StringIO()))
    window.show_library()
    model = window.library_view.model
    qtbot.waitUntil(lambda: root in model.thumbnails, timeout=10000)
    entry = next(entry for entry in window.library_view.entries if entry.root == root)
    assert (entry.title, entry.artist) == ("Example work", "Example artist")
    assert not model.thumbnails[root].isNull()
    assert entry.video is None
    detail = window.library_view.grid.itemDelegate()._detail(entry, False, None)
    assert detail.startswith("Example artist  ·  ")
