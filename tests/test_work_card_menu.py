"""Card menu of a work: three dots button, right click and each action (without really opening anything)."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox

from zapada.app import main_window
from zapada.app.library.library_view import LibraryView, menu_button_rect
from zapada.app.library.work_dialogs import EditWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.runtime import addons
from zapada.works import library
from zapada.works.work import WorkPaths


def create_work(base: Path, name: str, source_url: str = "https://example.com/v", kind: str = "video",
               with_midi: bool = True) -> Path:
    root = base / name
    work_root = root / "Transcription"
    (work_root / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    (root / "Video" / "original.mkv").write_text("video")
    document = {"version": 1, "title": name, "duration": 10.0, "created": "2026-01-01T00:00:00+00:00",
                 "source_url": source_url, "kind": kind}
    (work_root / "work.json").write_text(json.dumps(document))
    if with_midi:
        (work_root / "midi" / "piano-stem.notes.json").write_text("{}")
        (work_root / "midi" / "piano-stem.mid").write_bytes(b"MThd-audio")
        (work_root / "midi" / "omr.notes.json").write_text("{}")
        (work_root / "midi" / "omr.mid").write_bytes(b"MThd-omr")
    return root


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    app_settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    window = main_window.MainWindow(app_settings)
    qtbot.addWidget(window)
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    opened_urls = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened_urls.append(url) or True)
    window.opened_urls = opened_urls
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments, **options: QMessageBox.StandardButton.Yes)
    return window


def refresh_library(qtbot, window, expected_count: int) -> None:
    window.library_view.refresh()
    qtbot.waitUntil(lambda: window.library_view.has_scanned
                    and len(window.library_view.entries) == expected_count, timeout=5000)


def show_window(qtbot, window) -> None:
    window.resize(1200, 800)
    window.show()
    qtbot.waitExposed(window)


def menu_of(window, row: int = 0) -> QMenu:
    return window.library_view.build_card_menu(window.library_view.model.index(row))


def action_named(menu: QMenu, text: str):
    return next(action for action in menu.actions() if action.text() == text)


def test_the_menu_has_the_entries_in_order(qtbot, window, tmp_path):
    create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    row_texts = [action.text() for action in menu_of(window).actions() if not action.isSeparator()]
    assert row_texts == ["Open", "Show steps", "Edit...", "Recreate...", "Show in folder", "Export score...",
                      "Copy source link", "Delete..."]


def test_the_three_dots_button_opens_the_menu(qtbot, window, tmp_path, monkeypatch):
    create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    show_window(qtbot, window)
    opened_urls = []
    monkeypatch.setattr(LibraryView, "exec_card_menu", staticmethod(lambda menu, position: opened_urls.append(menu)))
    view = window.library_view.grid
    button = menu_button_rect(view.visualRect(window.library_view.model.index(0)))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, button.center())
    assert len(opened_urls) == 1
    assert "Edit..." in [action.text() for action in opened_urls[0].actions()]


def test_a_click_outside_the_button_does_not_open_the_menu(qtbot, window, tmp_path, monkeypatch):
    create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    show_window(qtbot, window)
    monkeypatch.setattr(LibraryView, "exec_card_menu",
                        staticmethod(lambda menu, position: pytest.fail("must not open the menu")))
    view = window.library_view.grid
    rect = view.visualRect(window.library_view.model.index(0))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(rect.left() + 30, rect.top() + 30))


def test_right_click_opens_the_same_menu(qtbot, window, tmp_path, monkeypatch):
    create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    show_window(qtbot, window)
    opened_urls = []
    monkeypatch.setattr(LibraryView, "exec_card_menu", staticmethod(lambda menu, position: opened_urls.append(menu)))
    view = window.library_view.grid
    rect = view.visualRect(window.library_view.model.index(0))
    window.library_view._show_card_menu(rect.center())
    assert len(opened_urls) == 1


def test_edit_writes_the_title(qtbot, window, tmp_path, monkeypatch):
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)

    def run_action(dialog):
        dialog.title_edit.setText("New title")
        return EditWorkDialog.DialogCode.Accepted

    monkeypatch.setattr(EditWorkDialog, "exec", run_action)
    action_named(menu_of(window), "Edit...").trigger()
    qtbot.waitUntil(lambda: window.library_view.model.visible[0].title == "New title", timeout=5000)
    assert json.loads(WorkPaths(root).work_file.read_text(encoding="utf-8"))["title"] == "New title"


def test_edit_with_running_jobs_is_disabled_with_a_reason(qtbot, window, tmp_path):
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    window.library_view.set_activity({root: 0.5}, {})
    menu = menu_of(window)
    for text in ("Edit...", "Recreate..."):
        assert not action_named(menu, text).isEnabled()
        assert "job is running" in action_named(menu, text).toolTip()


def test_recreate_queues_the_fetch_with_a_backup_and_the_pipeline_follows(qtbot, window, tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.write_text("video")
    root = create_work(tmp_path / "quick", "q1", source_url=source.resolve().as_uri())
    refresh_library(qtbot, window, 1)
    monkeypatch.setattr(main_window, "confirm_work_recreation", lambda title, parent: True)
    window.recreate_work(root)
    job = window.queue.jobs[0]
    assert job.stage == "fetch"
    assert job.arguments == ["fetch", str(source.resolve()), str(root), "--title", "q1", "--force"]
    assert job.before_start is not None
    assert len(window.tasks.sessions) == 1 and window.tasks.sessions[0].fetch_job is job
    window.tasks.sessions[0].start_pipeline(root)
    assert [job.stage for job in window.queue.jobs] == ["fetch", "separate-stems", "curate-stems", "analyze", "beats"]


def test_recreate_without_the_source_explains_and_does_nothing(qtbot, window, tmp_path, monkeypatch):
    root = create_work(tmp_path / "quick", "q1", source_url=(tmp_path / "deleted.mp4").as_uri())
    refresh_library(qtbot, window, 1)
    notices = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: notices.append(args[2]))
    monkeypatch.setattr(main_window, "confirm_work_recreation",
                        lambda title, parent: pytest.fail("must not ask for confirmation"))
    window.recreate_work(root)
    assert len(notices) == 1 and "not available" in notices[0]
    assert not window.queue.jobs and not window.tasks.sessions


def test_a_cancelled_recreate_queues_nothing(qtbot, window, tmp_path, monkeypatch):
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    monkeypatch.setattr(main_window, "confirm_work_recreation", lambda title, parent: False)
    window.recreate_work(root)
    assert not window.queue.jobs


def export_as(menu: QMenu, file_format: str) -> None:
    submenu = action_named(menu, "Export score...").menu()
    next(action for action in submenu.actions() if action.text() == file_format).trigger()


def test_midi_export_copies_the_best_source(qtbot, window, tmp_path, monkeypatch):
    create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    target = tmp_path / "output.mid"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    export_as(menu_of(window), "MIDI")
    assert target.read_bytes() == b"MThd-audio"
    assert not window.queue.jobs
    window.settings.default_source = "omr"
    export_as(menu_of(window), "MIDI")
    assert target.read_bytes() == b"MThd-omr"


def test_a_cancelled_midi_export_writes_nothing(qtbot, window, tmp_path, monkeypatch):
    create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    export_as(menu_of(window), "MIDI")
    assert not list(tmp_path.glob("*.mid"))


def test_without_notes_midi_export_warns_and_does_not_ask_where_to_save(qtbot, window, tmp_path, monkeypatch):
    create_work(tmp_path / "quick", "q1", with_midi=False)
    refresh_library(qtbot, window, 1)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: pytest.fail("must not ask"))
    export_as(menu_of(window), "MIDI")


def test_exporting_the_pdf_without_a_score_generates_it_and_then_asks_where_to_save(qtbot, window, tmp_path,
                                                                                  monkeypatch):
    # The PDF needs MuseScore: with it installed the score step is what engraves it.
    monkeypatch.setattr(addons, "is_musescore_available", lambda: True)
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    target = tmp_path / "score.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    export_as(menu_of(window), "PDF")
    # The work is not separated yet: its notes come first from the transcription of its tracks.
    assert [job.stage for job in window.queue.jobs] == ["transcribe-tracks", "score"]
    session = window.tasks.sessions[-1]
    dialog = window.tasks.dialogs[session]
    assert dialog.isVisible() and dialog.title_label.text() == "Generating score"
    assert dialog.final_button.text() == "Export PDF..."
    assert not target.exists()
    paths = WorkPaths(root)
    paths.score_dir.mkdir(parents=True, exist_ok=True)
    for suffix in ("musicxml", "tempo.json"):
        (paths.score_dir / f"piano-stem.{suffix}").write_text("{}")
    (paths.score_dir / "piano-stem.pdf").write_bytes(b"%PDF-score")
    for job in list(window.queue.jobs):
        window.queue._finish(job, JobStatus.DONE, exit_code=0)
    assert target.read_bytes() == b"%PDF-score"
    assert not dialog.isVisible()


def test_exporting_the_pdf_with_the_score_ready_queues_nothing(qtbot, window, tmp_path, monkeypatch):
    root = create_work(tmp_path / "quick", "q1")
    paths = WorkPaths(root)
    paths.score_dir.mkdir(parents=True, exist_ok=True)
    for suffix in ("musicxml", "tempo.json"):
        (paths.score_dir / f"piano-stem.{suffix}").write_text("{}")
    (paths.score_dir / "piano-stem.pdf").write_bytes(b"%PDF-score")
    refresh_library(qtbot, window, 1)
    target = tmp_path / "score.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    export_as(menu_of(window), "PDF")
    assert target.read_bytes() == b"%PDF-score"
    assert not window.queue.jobs


def test_copying_the_link_puts_the_url_in_the_clipboard(qtbot, window, tmp_path):
    create_work(tmp_path / "quick", "q1", source_url="https://example.com/watch?v=1")
    refresh_library(qtbot, window, 1)
    QApplication.clipboard().clear()
    action_named(menu_of(window), "Copy source link").trigger()
    assert QApplication.clipboard().text() == "https://example.com/watch?v=1"


def test_a_local_file_work_does_not_offer_to_copy_the_link(qtbot, window, tmp_path):
    create_work(tmp_path / "quick", "q1", source_url=(tmp_path / "x.mp4").as_uri())
    refresh_library(qtbot, window, 1)
    assert "Copy source link" not in [action.text() for action in menu_of(window).actions()]


def test_show_in_folder_calls_the_opener(qtbot, window, tmp_path):
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    action_named(menu_of(window), "Show in folder").trigger()
    assert window.opened_urls == [QUrl.fromLocalFile(str(root))]


def test_delete_still_asks_for_the_work(qtbot, window, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: False)
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    requests = []
    window.library_view.delete_requested.connect(requests.append)
    action_named(menu_of(window), "Delete...").trigger()
    assert requests == [root]


def test_while_importing_show_progress_remains_and_the_rest_is_disabled(qtbot, window, tmp_path):
    window.library_view.set_activity({tmp_path / "new": 0.2}, {tmp_path / "new": "New"})
    menu = menu_of(window)
    assert action_named(menu, "Show import progress").isEnabled()
    for text in ("Open", "Edit...", "Recreate..."):
        assert not action_named(menu, text).isEnabled()


def test_double_click_on_a_card_opens_the_work_only_once(qtbot, window, tmp_path):
    create_work(tmp_path / "quick", "Una")
    refresh_library(qtbot, window, 1)
    show_window(qtbot, window)
    opened_works = []
    window.library_view.open_requested.connect(opened_works.append)
    grid = window.library_view.grid
    center = grid.visualRect(window.library_view.model.index(0)).center()
    QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    QTest.mouseDClick(grid.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    assert len(opened_works) == 1
