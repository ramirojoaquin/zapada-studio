"""What the installed app adds to the main window, with real clicks: the one-click install offered when MuseScore or
Audiveris is missing, the first start window, the AppImage menu entry and the update notice (the network and the
browser are replaced)."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton

from zapada.app import main_window
from zapada.app.dialogs import engine_setup_dialog
from zapada.app.dialogs.engine_setup_dialog import EngineSetupDialog
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.ui.workers import wait_for_background_work
from zapada.errors import ErrorInfo
from zapada.runtime import updates


class OpenedUrls:
    """Replaces QDesktopServices: notes the addresses instead of opening a browser."""

    urls: list[str] = []

    @classmethod
    def openUrl(cls, url) -> bool:
        cls.urls.append(url.toString())
        return True


def make_window(qtbot, tmp_path, monkeypatch) -> main_window.MainWindow:
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(main_window.MainWindow, "_restore_jobs_height", lambda self: None)
    window = main_window.MainWindow(settings)
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    window.show()
    yield_cleanup(qtbot, window)
    return window


def yield_cleanup(qtbot, window) -> None:
    """Queued jobs never run here; they are cancelled before the window closes so it does not ask about them."""
    qtbot.addWidget(window, before_close_func=lambda widget: widget.queue.cancel_all())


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
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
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
    monkeypatch.setattr(main_window.engine_setup, "needs_setup", lambda: True)
    monkeypatch.setattr(main_window.installers, "ensure_appimage_desktop_entry", lambda: True)
    plan = {"variant": "cpu", "backend": "cpu", "gpu_name": "", "fallback_reason": "", "download_bytes": 480_000_000,
            "installed_bytes": 900_000_000, "free_bytes": 10**11, "has_space": True}
    monkeypatch.setattr(engine_setup_dialog, "read_plan", lambda: plan)
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.start_installed_app_tasks()
    dialog = window.findChildren(EngineSetupDialog)[0]
    qtbot.waitUntil(lambda: dialog.job is not None, timeout=5000)
    assert dialog.isVisible() and dialog.job.arguments == ["install-engines", "--variant", "cpu"]
    assert any("applications menu" in label.text() for toast in window.toasts.toasts()
               for label in toast.findChildren(QLabel))
    QTest.mouseClick(dialog.hide_button, Qt.MouseButton.LeftButton)
    assert dialog.job.is_active


def test_a_new_release_is_offered_and_download_opens_its_page(qtbot, tmp_path, monkeypatch):
    OpenedUrls.urls = []
    monkeypatch.setattr(main_window, "QDesktopServices", OpenedUrls)
    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setattr(main_window.engine_setup, "needs_setup", lambda: False)
    monkeypatch.setattr(main_window.installers, "ensure_appimage_desktop_entry", lambda: False)
    page = "https://github.com/ramirojoaquin/zapada-studio/releases/tag/v9.0.0"
    monkeypatch.setattr(main_window.updates, "check_for_update",
                        lambda: updates.Update("9.0.0", page, "https://example.invalid/z.AppImage", 1))
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.start_installed_app_tasks()
    window.check_for_updates()
    qtbot.waitUntil(lambda: toast_button(window, "Download") is not None, timeout=5000)
    QTest.mouseClick(toast_button(window, "Download"), Qt.MouseButton.LeftButton)
    assert OpenedUrls.urls == [page]
    window.update_timer.stop()
    wait_for_background_work()


def start_bundled_window(qtbot, tmp_path, monkeypatch, asked: list) -> main_window.MainWindow:
    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setattr(main_window.engine_setup, "needs_setup", lambda: False)
    monkeypatch.setattr(main_window.installers, "ensure_appimage_desktop_entry", lambda: False)
    monkeypatch.setattr(main_window.updates, "check_for_update", lambda: asked.append(True))
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.start_installed_app_tasks()
    return window


def test_turning_the_update_check_off_in_settings_stops_asking_for_releases(qtbot, tmp_path, monkeypatch):
    monkeypatch.delenv(updates.NO_UPDATE_CHECK_ENV, raising=False)
    asked = []
    window = start_bundled_window(qtbot, tmp_path, monkeypatch, asked)
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.update_check.isEnabled() and dialog.update_check.isChecked()

    QTest.mouseClick(dialog.update_check, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(8, dialog.update_check.height() // 2))
    dialog.save()
    window.check_for_updates()
    wait_for_background_work()

    assert not window.settings.is_update_check_enabled and asked == []
    window.settings.is_update_check_enabled = True
    window.check_for_updates()
    qtbot.waitUntil(lambda: asked == [True], timeout=5000)
    window.update_timer.stop()
    wait_for_background_work()


def test_the_no_update_check_variable_turns_the_check_off_and_disables_the_setting(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv(updates.NO_UPDATE_CHECK_ENV, "1")
    asked = []
    window = start_bundled_window(qtbot, tmp_path, monkeypatch, asked)
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)

    window.check_for_updates()
    wait_for_background_work()

    assert asked == [] and not dialog.update_check.isEnabled() and not dialog.update_check.isChecked()
    window.update_timer.stop()
