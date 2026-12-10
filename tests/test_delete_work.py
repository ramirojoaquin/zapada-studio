"""Deleting a work from the gallery: what goes to the trash, settings cleanup, refusal with jobs and failure."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMessageBox

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.library import library_view
from zapada.app.library.library_view import LibraryView
from zapada.app.settings import AppSettings, work_key
from zapada.app.tasks.jobs import JobQueue
from zapada.works import library


def create_work(base: Path, name: str, proxy: Path | None = None, extra: str | None = None) -> Path:
    root = base / name
    work_root = root / "Transcripcion"
    (work_root / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    (root / "Video" / "original.mkv").write_text("video")
    document = {"version": 1, "title": name, "duration": 10.0, "created": "2026-01-01T00:00:00+00:00"}
    if proxy is not None:
        proxy.parent.mkdir(parents=True, exist_ok=True)
        proxy.write_text("proxy")
        document["proxy"] = str(proxy)
    (work_root / "obra.json").write_text(json.dumps(document))
    if extra:
        (root / extra).write_text("mío")
    return root


class FakeTrash:
    """Fake trash: moves to a tmp folder; fails for the given paths."""

    def __init__(self, target: Path, failing_paths: set[Path] | None = None) -> None:
        self.target = target
        self.failing_paths = failing_paths or set()
        self.moved: list[Path] = []

    def __call__(self, path: Path) -> bool:
        if path in self.failing_paths:
            return False
        self.target.mkdir(exist_ok=True)
        path.rename(self.target / f"{len(self.moved)}-{path.name}")
        self.moved.append(path)
        return True


@pytest.fixture
def proxies(tmp_path, monkeypatch):
    folder = tmp_path / "proxies"
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(folder))
    return folder


def test_sends_the_whole_folder_and_the_proxy_to_the_trash(tmp_path, proxies):
    root = create_work(tmp_path / "quick", "q1", proxy=proxies / "a-720-intra.mp4")
    trash = FakeTrash(tmp_path / "trash")
    library.trash_work(root, trash)
    assert not root.exists()
    assert not (proxies / "a-720-intra.mp4").exists()
    assert trash.moved == [root.resolve(), proxies / "a-720-intra.mp4"]


def test_a_folder_with_foreign_files_only_sends_its_own(tmp_path, proxies):
    root = create_work(tmp_path / "projects", "Mi proyecto", extra="notas-personales.txt")
    trash = FakeTrash(tmp_path / "trash")
    library.trash_work(root, trash)
    assert (root / "notas-personales.txt").read_text() == "mío"
    assert not (root / "Video").exists() and not (root / "Transcripcion").exists()
    assert root.is_dir()


def test_a_proxy_outside_the_proxies_folder_is_not_touched(tmp_path, proxies):
    other_job = tmp_path / "otro" / "video.mp4"
    root = create_work(tmp_path / "quick", "q1", proxy=other_job)
    library.trash_work(root, FakeTrash(tmp_path / "trash"))
    assert other_job.read_text() == "proxy"


def test_if_the_trash_fails_nothing_else_is_moved(tmp_path, proxies):
    proxy = proxies / "a-720-intra.mp4"
    root = create_work(tmp_path / "quick", "q1", proxy=proxy)
    trash = FakeTrash(tmp_path / "trash", failing_paths={root.resolve()})
    with pytest.raises(library.LibraryError):
        library.trash_work(root, trash)
    assert (root / "Transcripcion" / "obra.json").is_file()
    assert proxy.is_file()
    assert trash.moved == []


def test_does_not_touch_a_folder_that_is_not_a_work(tmp_path):
    folder = tmp_path / "cualquiera"
    folder.mkdir()
    with pytest.raises(library.LibraryError):
        library.trash_work(folder, FakeTrash(tmp_path / "trash"))
    assert folder.is_dir()


def test_forgetting_the_work_deletes_only_its_keys(tmp_path):
    app_settings = AppSettings(QSettings(str(tmp_path / "a.ini"), QSettings.Format.IniFormat))
    first, second = tmp_path / "uno", tmp_path / "otro"
    first.mkdir()
    second.mkdir()
    for root in (first, second):
        app_settings.set_work_state(root, 12.0, 80)
    app_settings.forget_work(first)
    assert not [key for key in app_settings.store.allKeys() if work_key(first) in key]
    assert app_settings.work_speed(second) == 80


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch, proxies):
    app_settings = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(main_window, "move_path_to_trash", FakeTrash(tmp_path / "trash"))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    window = main_window.MainWindow(app_settings)
    qtbot.addWidget(window)
    return window


def refresh_library(qtbot, window, expected_count: int) -> None:
    window.library_view.refresh()
    qtbot.waitUntil(lambda: window.library_view.has_scanned
                    and len(window.library_view.entries) == expected_count, timeout=5000)


def test_deleting_from_the_gallery_removes_the_card_and_the_settings(qtbot, window, tmp_path, monkeypatch):
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    window.settings.set_work_state(root, 5.0, 90)
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: True)
    window.library_view.delete_requested.emit(root)
    qtbot.waitUntil(lambda: not window.library_view.entries, timeout=5000)
    assert not root.exists()
    assert not [key for key in window.settings.store.allKeys() if work_key(root) in key]


def test_cancelling_the_confirmation_touches_nothing(qtbot, window, tmp_path, monkeypatch):
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: False)
    window.delete_work(root)
    assert (root / "Transcripcion" / "obra.json").is_file()


def test_refuses_while_a_job_of_that_work_runs(qtbot, window, tmp_path, monkeypatch):
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    monkeypatch.setattr(JobQueue, "has_active_jobs", lambda self, work_root=None: work_root == root)
    notices = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: notices.append(args[2]))
    monkeypatch.setattr(main_window, "confirm_work_deletion",
                        lambda title, parent: pytest.fail("no debe pedir confirmación"))
    window.delete_work(root)
    assert len(notices) == 1 and "jobs in progress" in notices[0]
    assert root.is_dir()


def test_if_the_trash_fails_a_toast_says_so_and_everything_stays(qtbot, window, tmp_path, monkeypatch):
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    window.settings.set_work_state(root, 5.0, 90)
    monkeypatch.setattr(main_window, "move_path_to_trash", lambda path: False)
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: True)
    window.delete_work(root)
    assert (root / "Transcripcion" / "obra.json").is_file()
    assert window.settings.work_speed(root) == 90
    assert len(window.toasts.toasts()) == 1


def test_the_delete_key_and_the_menu_ask_to_delete(qtbot, tmp_path):
    root = create_work(tmp_path / "quick", "q1")
    view = LibraryView()
    qtbot.addWidget(view)
    view.resize(900, 600)
    view.show()
    view._on_works_found(library.find_works(tmp_path / "projects", tmp_path / "quick"))
    view.grid.setFocus()
    with qtbot.waitSignal(view.delete_requested) as blocker:
        QTest.keyClick(view.grid, Qt.Key.Key_Delete)
    assert blocker.args == [root]
    with qtbot.waitSignal(view.delete_requested) as blocker:
        view._request_delete(view.model.index(0))
    assert blocker.args == [root]


def test_the_confirmation_names_the_work_and_uses_the_danger_button(qtbot, monkeypatch):
    captured = {}

    def run_action(box):
        captured["texto"] = box.text() + box.informativeText()
        captured["peligro"] = [button for button in box.buttons() if button.property("variant") == "danger-solid"]
        captured["cancelar"] = box.defaultButton().text()

    monkeypatch.setattr(QMessageBox, "exec", run_action)
    assert library_view.confirm_work_deletion("Nocturno 9") is False
    assert "Nocturno 9" in captured["texto"] and "trash" in captured["texto"]
    assert len(captured["peligro"]) == 1
    assert captured["cancelar"].replace("&", "") == "Cancel"


def test_the_toast_of_a_library_error_follows_the_language(qtbot, window, tmp_path, monkeypatch):
    root = create_work(tmp_path / "quick", "q1")
    refresh_library(qtbot, window, 1)
    monkeypatch.setattr(main_window, "move_path_to_trash", lambda path: False)
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: True)
    window.delete_work(root)
    label = window.toasts.toasts()[0].findChildren(QLabel)[1]
    assert label.text().startswith("Could not move \"q1\" to the trash: Could not move ")
    assert install_language("es")
    try:
        assert label.text().startswith("No se pudo mover \"q1\" a la papelera: No se pudo mandar ")
    finally:
        install_language("en")


def test_sends_the_optimize_proxies_of_the_work_to_the_trash(tmp_path, proxies, monkeypatch):
    from zapada.works import work

    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(proxies))
    root = create_work(tmp_path / "quick", "q1")
    document = json.loads((root / "Transcripcion" / "obra.json").read_text())
    (root / "Transcripcion" / "obra.json").write_text(json.dumps({**document, "id": "abc"}))
    proxies.mkdir()
    own_files = [work.mix_proxy_path(root, "abc", "111111111111"), work.mix_proxy_path(root, "abc", "222222222222")]
    old = proxies / "abc-mix-333333333333.flac"
    foreign_files = [proxies / "otra-mix-444444444444.flac",
                     work.mix_proxy_path(tmp_path / "otra" / "q1", "abc", "555555555555")]
    for path in [*own_files, old, *foreign_files]:
        path.write_text("mezcla")
    trash = FakeTrash(tmp_path / "trash")
    library.trash_work(root, trash)
    assert trash.moved == [root.resolve(), *sorted(own_files), old]
    assert all(path.is_file() for path in foreign_files)
