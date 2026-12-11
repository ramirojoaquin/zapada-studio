"""Cola de importación, búsqueda de YouTube y listas (COMP-22, COMP-23 y COMP-24) con clics reales sobre el cuadro de
obra nueva y el panel de trabajos. Los buscadores y listadores son falsos con salidas de yt-dlp grabadas (sin red) y la
cola no arranca procesos."""
from __future__ import annotations

import functools
import io
import json
import shutil
from pathlib import Path

import pytest
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work
from PySide6.QtCore import QBuffer, QIODevice, QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox, QToolButton

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_loader
from zapada.app.work.work_view import WorkView
from zapada.progress import ProgressReporter
from zapada.works import fetch, library, media_listing
from zapada.works.media import MediaKind
from zapada.works.media_listing import Listing
from zapada.works.modes import MODE_PIANO_SOLO
from zapada.works.work import WorkPaths

LEFT = Qt.MouseButton.LeftButton
FIXTURES = Path(__file__).parent / "fixtures" / "ytdlp"
CHECKBOX_LEFT = 10


def make_png() -> bytes:
    image = QImage(32, 18, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.darkCyan)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


PNG = make_png()


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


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
    """La búsqueda, la lista y las miniaturas salen de las grabaciones; guarda lo que se pidió."""
    calls: dict[str, list] = {"search": [], "listing": [], "thumbnails": []}

    def search(query, limit=10, run=None):
        calls["search"].append(query)
        text = (FIXTURES / "search-bach.jsonl").read_text(encoding="utf-8")
        return media_listing.parse_search_output(text)

    def read(url, run=None):
        calls["listing"].append(url)
        entries = tuple(media_listing.parse_listing((FIXTURES / "playlist-soundcloud.json").read_text(
            encoding="utf-8")).entries)
        return Listing("Álbum de ejemplo", entries + entries[:1], True)

    def download(url):
        calls["thumbnails"].append(url)
        return PNG

    monkeypatch.setattr(media_listing, "search_videos", search)
    monkeypatch.setattr(media_listing, "read_listing", read)
    monkeypatch.setattr(media_listing, "download_thumbnail_bytes", download)
    return calls


def click(widget) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, widget.rect().center())


def click_radio(radio) -> None:
    QTest.mouseClick(radio, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(10, radio.height() // 2))


def check_result(dialog: NewWorkDialog, row: int) -> None:
    """Marca un resultado con un clic sobre su casilla."""
    results = dialog.search_panel.results
    rect = results.visualItemRect(results.item(row))
    QTest.mouseClick(results.viewport(), LEFT, Qt.KeyboardModifier.NoModifier,
                     QPoint(rect.left() + CHECKBOX_LEFT, rect.center().y()))


def drive_dialog(window, qtbot, steps) -> None:
    """Abre el cuadro de obra nueva desde la acción, corre `steps(dialog)` con clics reales y acepta."""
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


def finish_session(window, session) -> None:
    """La importación termina entera: el fetch deja la obra y cada paso encolado termina bien, también los que se
    encolan al terminar otro (lo que sigue a la curación de las pistas)."""
    paths = WorkPaths(session.root)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": session.title, "kind": "audio"}), encoding="utf-8")
    window.queue._finish(session.fetch_job, JobStatus.DONE, exit_code=0)
    while active := [job for job in session.jobs if job.is_active]:
        window.queue._finish(active[0], JobStatus.DONE, exit_code=0)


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
    assert "Canal de ejemplo" in first
    assert "2:45" in first
    qtbot.waitUntil(lambda: not dialog.search_panel.results.item(0).icon().isNull(), timeout=5000)
    assert len(fake_site["thumbnails"]) == 3


def test_search_choose_and_create_starts_one_import_per_chosen_result(qtbot, window, fake_site):
    def steps(dialog):
        search_and_wait(dialog, qtbot, "bach")
        check_result(dialog, 1)
        assert [entry.title for entry in dialog.search_panel.checked_entries()] == [
            "Preludio nº1 en Do Mayor - J.S.Bach - BWV 846"]

    drive_dialog(window, qtbot, steps)
    assert len(window.tasks.sessions) == 1
    session = window.tasks.sessions[0]
    assert session.request.source == "https://www.youtube.com/watch?v=" + session.request.source.rpartition("=")[2]
    assert session.request.name == "Preludio nº1 en Do Mayor - J.S.Bach - BWV 846"
    assert session.fetch_job.arguments[:2] == ["fetch", session.request.source]
    assert session.fetch_job.arguments[session.fetch_job.arguments.index("--title") + 1] == session.request.name
    assert window.tasks.dialogs[session].isVisible()


def test_pick_three_of_five_cancel_one_and_open_another_work_while_it_processes(qtbot, window, fake_site, tmp_path):
    source = "https://soundcloud.com/artista-ejemplo/sets/album-ejemplo"

    def steps(dialog):
        dialog.source_edit.setText(source)
        click(dialog.search_panel.list_button)
        qtbot.waitUntil(lambda: dialog.search_panel.results.count() == 5, timeout=5000)
        for row in (0, 2, 4):
            check_result(dialog, row)
        assert len(dialog.search_panel.checked_entries()) == 3
        click_radio(dialog.mode_radios[MODE_PIANO_SOLO])

    drive_dialog(window, qtbot, steps)
    batch = window.tasks.import_batch
    assert fake_site["listing"] == [source]
    assert batch.current_request is not None and len(batch.waiting) == 2
    assert [session.request.source for session in window.tasks.sessions] == [batch.current_request.source]
    assert not window.tasks.dialogs[window.tasks.sessions[0]].isVisible()
    strip = window.jobs_panel.import_queue
    assert strip.isVisible()
    waiting_names = [request.name for request in batch.waiting]

    click(strip.findChild(QToolButton, "CancelWaitingImport0"))
    assert [request.name for request in batch.waiting] == [waiting_names[1]]

    other = make_mix_work(tmp_path / "other").root
    window.open_work(other)
    assert window.queue.priority_root == other
    window.queue.enqueue("Otro paso", ["x"], other, "analyze")
    assert window.queue._queue_order()[0].work_root == other

    first = window.tasks.sessions[0]
    finish_session(window, first)
    qtbot.waitUntil(lambda: batch.current is not None and batch.current is not first, timeout=5000)
    assert batch.current_request.name == waiting_names[1]
    assert window.tasks.sessions[-1].request.source == batch.current_request.source
    assert window.tasks.sessions[-1] is not first
    assert not batch.waiting
    window.show_library()
    assert window.queue.priority_root is None


def test_cancel_all_empties_the_queue_and_cancels_the_running_import(qtbot, window, fake_site):
    def steps(dialog):
        dialog.source_edit.setText("https://soundcloud.com/artista-ejemplo/sets/album-ejemplo")
        click(dialog.search_panel.list_button)
        qtbot.waitUntil(lambda: dialog.search_panel.results.count() == 5, timeout=5000)
        click(dialog.search_panel.select_all_button)
        assert len(dialog.search_panel.checked_entries()) == 5

    drive_dialog(window, qtbot, steps)
    batch = window.tasks.import_batch
    assert len(batch.waiting) == 4
    session = window.tasks.sessions[0]
    click(window.jobs_panel.import_queue.cancel_all_button)
    assert not batch.waiting
    assert session.fetch_job.status == JobStatus.CANCELLED
    qtbot.waitUntil(lambda: batch.current is None, timeout=5000)
    assert not window.jobs_panel.import_queue.isVisible()
    assert len(window.tasks.sessions) == 1


def test_select_none_and_select_all_buttons_set_every_result(qtbot, window, fake_site):
    dialog = NewWorkDialog("", True)
    qtbot.addWidget(dialog)
    dialog.show()
    search_and_wait(dialog, qtbot, "bach")
    panel = dialog.search_panel
    click(panel.select_all_button)
    assert len(panel.checked_entries()) == panel.results.count() == 3
    assert panel.selected_label.text() == "3 of 3 selected"
    click(panel.select_none_button)
    assert panel.checked_entries() == []
    assert len(dialog.requests()) == 1


def test_the_palette_actions_exist_and_the_search_one_opens_the_dialog_on_the_search_box(qtbot, window, fake_site):
    assert {"search_youtube", "cancel_import_queue"} <= set(window.actions_by_id)
    seen = {}

    def inspect() -> None:
        dialog = QApplication.activeModalWidget()
        search_edit = dialog.search_panel.search_edit
        seen["focus"] = search_edit.hasFocus() or dialog.focusWidget() is search_edit
        dialog.reject()

    QTimer.singleShot(50, inspect)
    window.actions_by_id["search_youtube"].trigger()
    assert seen["focus"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="hace falta ffmpeg")
def test_the_cover_and_artist_from_an_audio_source_without_video_show_on_the_library_card(
        qtbot, window, monkeypatch, tmp_path):
    root = tmp_path / "quick" / "soundcloud"
    paths = WorkPaths(root)
    paths.video_dir.mkdir(parents=True)
    info_file = fetch.info_file_for(paths)
    info_file.write_text((FIXTURES / "info-soundcloud.json").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(fetch, "download_thumbnail_bytes", lambda url: PNG)
    identity = fetch.identity_from_metadata("https://soundcloud.com/artista-ejemplo/obra-ejemplo", json.loads(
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
    assert (entry.title, entry.artist) == ("Obra de ejemplo", "Artista de ejemplo")
    assert not model.thumbnails[root].isNull()
    assert entry.video is None
    detail = window.library_view.grid.itemDelegate()._detail(entry, False, None)
    assert detail.startswith("Artista de ejemplo  ·  ")
