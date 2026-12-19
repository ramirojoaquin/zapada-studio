"""What the installed app adds to the main window, with real clicks: the one-click install offered when MuseScore or
Audiveris is missing, the first start window and the AppImage menu entry. The update flow is in
test_update_flow_e2e.py."""
from __future__ import annotations

import threading

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton
from qt_lifetimes import is_gone

from zapada.app import main_window
from zapada.app.dialogs import engine_setup_dialog
from zapada.app.dialogs.engine_setup_dialog import EngineSetupDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.errors import ErrorInfo


def make_window(qtbot, tmp_path, monkeypatch) -> main_window.MainWindow:
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(main_window.MainWindow, "_restore_jobs_height", lambda self: None)
    window = main_window.MainWindow(settings)
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    window.show()
    qtbot.addWidget(window)
    return window


def click(qtbot, button: QPushButton) -> None:
    """Clicks a button once its layout was applied: a button that has just been shown has no size until the event loop
    runs the pending layout, and a click at the centre of an empty rectangle misses it under load."""
    qtbot.waitUntil(lambda: button.isVisible() and button.width() > 0 and button.height() > 0, timeout=5000)
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def toast_button(window, text: str) -> QPushButton | None:
    buttons = [button for toast in window.toasts.toasts() for button in toast.findChildren(QPushButton)
               if button.text() == text]
    return buttons[0] if buttons else None


def test_a_step_without_musescore_offers_to_install_it_and_the_click_queues_it(qtbot, tmp_path, monkeypatch):
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.jobs_dock.show()
    job = window.queue.enqueue("Import score", ["import-score", "a.mscz", str(tmp_path)], tmp_path, "import-score")
    job.error = ErrorInfo("musescore-missing", {"path": "/data/vendor/musescore"})
    window.queue._finish(job, JobStatus.FAILED, exit_code=1)
    button = toast_button(window, "Install MuseScore")
    assert button is not None
    click(qtbot, button)
    installs = [queued for queued in window.queue.jobs if queued.stage == "install-addon"]
    assert [queued.arguments for queued in installs] == [["install-addon", "musescore"]]
    assert toast_button(window, "Install Audiveris") is None


def test_a_checkout_starts_without_any_installed_app_task(qtbot, tmp_path, monkeypatch):
    monkeypatch.delenv("ZAPADA_BUNDLE_DIR", raising=False)
    monkeypatch.delenv("APPIMAGE", raising=False)
    monkeypatch.delenv("ZAPADA_ENGINE_MANIFESTS", raising=False)
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.start_installed_app_tasks()
    assert not window.findChildren(EngineSetupDialog) and not window.toasts.toasts()


def test_the_first_start_opens_the_engine_window_and_the_appimage_joins_the_menu(qtbot, tmp_path, monkeypatch):
    monkeypatch.delenv("ZAPADA_BUNDLE_DIR", raising=False)
    monkeypatch.setattr(main_window.engine_setup, "setup_mode", lambda languages=(): "install")
    monkeypatch.setattr(main_window.installers, "ensure_appimage_desktop_entry", lambda: True)
    plan = {"variant": "cpu", "backend": "cpu", "gpu_name": "", "fallback_reason": "", "download_bytes": 480_000_000,
            "installed_bytes": 900_000_000, "disk_bytes": 1_380_000_000, "free_bytes": 10**11, "has_space": True}
    monkeypatch.setattr(engine_setup_dialog, "read_plan", lambda languages=(): plan)
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.start_installed_app_tasks()
    dialog = window.findChildren(EngineSetupDialog)[0]
    qtbot.waitUntil(lambda: dialog.job is not None, timeout=5000)
    arguments = dialog.job.arguments
    assert dialog.isVisible() and arguments[:3] == ["install-engines", "--variant", "cpu"]
    assert "--languages" in arguments
    assert any("applications menu" in label.text() for toast in window.toasts.toasts()
               for label in toast.findChildren(QLabel))
    click(qtbot, dialog.hide_button)
    assert dialog.job.is_active


def test_an_old_engine_is_checked_in_the_window_and_never_on_the_interface_thread(qtbot, tmp_path, monkeypatch):
    monkeypatch.delenv("ZAPADA_BUNDLE_DIR", raising=False)
    monkeypatch.setattr(main_window.installers, "ensure_appimage_desktop_entry", lambda: False)
    monkeypatch.setattr(main_window.engine_setup, "needs_engine_scan", lambda environ=None: True)
    interface_thread = threading.get_ident()
    asked_from = []

    def setup_mode(languages=(), environ=None):
        asked_from.append(threading.get_ident())
        return None

    monkeypatch.setattr(main_window.engine_setup, "setup_mode", setup_mode)
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.start_installed_app_tasks()
    dialog = window.findChildren(EngineSetupDialog)[0]
    assert dialog.message.text() == "Checking the installed AI engine..."
    qtbot.waitUntil(lambda: is_gone(dialog) or not dialog.isVisible(), timeout=5000)
    assert asked_from and interface_thread not in asked_from and dialog.job is None
