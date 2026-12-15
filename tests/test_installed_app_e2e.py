"""What the installed app adds to the main window, with real clicks: the one-click install offered when MuseScore or
Audiveris is missing, the first start window, the AppImage menu entry and the update notice (the network and the
browser are replaced)."""
from __future__ import annotations

import hashlib
import threading

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton

from zapada.app import main_window, update_controller
from zapada.app.dialogs import engine_setup_dialog
from zapada.app.dialogs.engine_setup_dialog import EngineSetupDialog
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.ui.workers import wait_for_background_work
from zapada.errors import ErrorInfo
from zapada.runtime import update_install, updates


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


def test_a_new_release_is_offered_and_download_opens_its_page(qtbot, tmp_path, monkeypatch):
    OpenedUrls.urls = []
    monkeypatch.setattr(update_controller, "QDesktopServices", OpenedUrls)
    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setattr(main_window.engine_setup, "setup_mode", lambda languages=(): None)
    monkeypatch.setattr(main_window.installers, "ensure_appimage_desktop_entry", lambda: False)
    page = "https://github.com/ramirojoaquin/zapada-studio/releases/tag/v9.0.0"
    monkeypatch.setattr(updates, "check_for_update",
                        lambda: updates.Update("9.0.0", page, "https://example.invalid/z.AppImage", 1))
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.start_installed_app_tasks()
    window.update_controller.check()
    qtbot.waitUntil(lambda: toast_button(window, "Download") is not None, timeout=5000)
    click(qtbot, toast_button(window, "Download"))
    assert OpenedUrls.urls == [page]
    window.update_controller.timer.stop()
    wait_for_background_work()


def start_bundled_window(qtbot, tmp_path, monkeypatch, asked: list) -> main_window.MainWindow:
    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setattr(main_window.engine_setup, "setup_mode", lambda languages=(): None)
    monkeypatch.setattr(main_window.installers, "ensure_appimage_desktop_entry", lambda: False)
    monkeypatch.setattr(updates, "check_for_update", lambda: asked.append(True))
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.start_installed_app_tasks()
    return window


def choose_update_mode(qtbot, window, mode: str) -> SettingsDialog:
    """Opens the settings and clicks the mode in the segmented control like a person would."""
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)
    dialog.show()
    choice = dialog.update_mode_choice
    assert choice.isEnabled()
    QTest.mouseClick(choice.button(mode), Qt.MouseButton.LeftButton)
    dialog.save()
    return dialog


def test_the_updates_setting_offers_automatic_notify_only_and_off_and_off_stops_asking(qtbot, tmp_path, monkeypatch):
    monkeypatch.delenv(updates.NO_UPDATE_CHECK_ENV, raising=False)
    asked = []
    window = start_bundled_window(qtbot, tmp_path, monkeypatch, asked)
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)
    choice = dialog.update_mode_choice
    assert [choice.button(code).text() for code in ("automatic", "notify", "off")] == [
        "Automatic", "Notify only", "Off"]
    assert choice.current() == updates.AUTOMATIC

    choose_update_mode(qtbot, window, updates.OFF)
    window.update_controller.check()
    wait_for_background_work()

    assert window.settings.update_mode == updates.OFF and asked == []
    window.settings.update_mode = updates.NOTIFY
    window.update_controller.check()
    qtbot.waitUntil(lambda: asked == [True], timeout=5000)
    window.update_controller.timer.stop()
    wait_for_background_work()


def test_the_no_update_check_variable_turns_the_check_off_and_disables_the_setting(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv(updates.NO_UPDATE_CHECK_ENV, "1")
    asked = []
    window = start_bundled_window(qtbot, tmp_path, monkeypatch, asked)
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)

    window.update_controller.check()
    wait_for_background_work()

    assert asked == [] and not dialog.update_mode_choice.isEnabled()
    assert dialog.update_mode_choice.current() == updates.OFF
    window.update_controller.timer.stop()


PACKAGE = b"the new installer" * 50


def automatic_window(qtbot, tmp_path, monkeypatch, mode: str, is_authentic: bool = True, notes: str = ""):
    """A bundled app that finds version 9.0.0 whose installer download and installation are replaced: the package is
    a file in the temporary folder and `launch` notes what it would run instead of replacing the app."""
    monkeypatch.delenv(updates.NO_UPDATE_CHECK_ENV, raising=False)
    package = tmp_path / "Zapada-Studio-9.0.0-x86_64.AppImage"
    update = updates.Update("9.0.0", "https://example.invalid/page", "https://example.invalid/" + package.name,
                            len(PACKAGE), hashlib.sha256(PACKAGE).hexdigest(), is_authentic, notes)
    downloads, launches = [], []

    def download(received, *arguments, **options):
        downloads.append(received)
        package.write_bytes(PACKAGE)
        return package

    monkeypatch.setattr(updates, "check_for_update", lambda: update)
    monkeypatch.setattr(update_install, "detect_target",
                        lambda: update_install.InstallTarget("appimage", tmp_path / "Zapada.AppImage"))
    monkeypatch.setattr(update_install, "download_update", download)
    monkeypatch.setattr(update_install, "launch",
                        lambda plan, is_restart, **options: launches.append((plan, is_restart)))
    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setattr(main_window.engine_setup, "setup_mode", lambda languages=(): None)
    monkeypatch.setattr(main_window.installers, "ensure_appimage_desktop_entry", lambda: False)
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.settings.update_mode = mode
    window.start_installed_app_tasks()
    window.update_controller.check()
    return window, downloads, launches


def test_restart_to_update_downloads_in_the_background_then_closes_and_applies_with_a_restart(
        qtbot, tmp_path, monkeypatch):
    window, downloads, launches = automatic_window(qtbot, tmp_path, monkeypatch, updates.AUTOMATIC)
    qtbot.waitUntil(lambda: toast_button(window, "Restart to update") is not None, timeout=5000)
    assert len(downloads) == 1 and toast_button(window, "Download") is None and launches == []
    assert any("9.0.0 is ready to install" in label.text() for toast in window.toasts.toasts()
               for label in toast.findChildren(QLabel))

    monkeypatch.setattr(update_controller, "HANDOFF_MILLISECONDS", 1500)
    click(qtbot, toast_button(window, "Restart to update"))

    # Not silent: a window checks the installer and then says what happens next, before the app closes.
    dialog = window.update_controller.dialog
    assert dialog is not None and dialog.isVisible() and window.isVisible()
    qtbot.waitUntil(lambda: "will close now, install version 9.0.0 and open again" in dialog.message_label.text(),
                    timeout=5000)
    assert window.isVisible() and launches == [] and not dialog.cancel_button.isVisible()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=5000)
    (plan, is_restart), = launches
    assert is_restart is True and plan.package.read_bytes() == PACKAGE
    assert plan.target.kind == "appimage"
    window.update_controller.timer.stop()
    wait_for_background_work()


def test_the_ready_notice_offers_the_release_notes_before_installing(qtbot, tmp_path, monkeypatch):
    window, _downloads, launches = automatic_window(qtbot, tmp_path, monkeypatch, updates.AUTOMATIC,
                                                    notes="### Fixed\n\n- The updater is never silent.")
    qtbot.waitUntil(lambda: toast_button(window, "Restart to update") is not None, timeout=5000)
    qtbot.waitUntil(lambda: toast_button(window, "What's new") is not None, timeout=5000)
    click(qtbot, toast_button(window, "What's new"))
    dialog = window.update_controller.notes_dialog
    assert dialog is not None and dialog.isVisible() and launches == []
    assert "The updater is never silent." in dialog.notes_view.toPlainText()
    assert "9.0.0" in dialog.windowTitle()
    dialog.close()
    window.update_controller.timer.stop()
    wait_for_background_work()


def test_the_update_window_can_be_cancelled_while_it_checks_and_keeps_the_app_open(qtbot, tmp_path, monkeypatch):
    window, _downloads, launches = automatic_window(qtbot, tmp_path, monkeypatch, updates.AUTOMATIC)
    qtbot.waitUntil(lambda: toast_button(window, "Restart to update") is not None, timeout=5000)
    monkeypatch.setattr(update_controller, "HANDOFF_MILLISECONDS", 60_000)
    click(qtbot, toast_button(window, "Restart to update"))
    dialog = window.update_controller.dialog
    qtbot.waitUntil(lambda: "will close now" in dialog.message_label.text(), timeout=5000)
    window.update_controller.cancel_restart()
    assert not dialog.isVisible() and window.update_controller.dialog is None
    qtbot.wait(100)
    assert window.isVisible() and launches == []
    window.update_controller.timer.stop()
    wait_for_background_work()


def test_an_installer_that_fails_the_check_is_explained_and_nothing_is_closed(qtbot, tmp_path, monkeypatch):
    window, _downloads, launches = automatic_window(qtbot, tmp_path, monkeypatch, updates.AUTOMATIC)
    qtbot.waitUntil(lambda: toast_button(window, "Restart to update") is not None, timeout=5000)
    window.update_controller.pending[1].package.write_bytes(b"corrupted")
    click(qtbot, toast_button(window, "Restart to update"))
    dialog = window.update_controller.dialog
    qtbot.waitUntil(lambda: dialog.close_button.isVisible(), timeout=5000)
    assert "did not pass the check" in dialog.message_label.text() and window.update_controller.pending is None
    click(qtbot, dialog.close_button)
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=5000)
    assert window.isVisible() and launches == []
    window.update_controller.timer.stop()
    wait_for_background_work()


def test_a_failed_update_is_told_at_the_next_start_with_its_log(qtbot, tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setenv("ZAPADA_LOGS_DIR", str(logs))
    (logs / update_install.RESULT_FILE).write_text(
        '{"status": "failed", "version": "9.0.0", "reason": "msiexec exit code 1603", "log": "' +
        str(logs / "update-x.log").replace("\\", "/") + '"}', encoding="utf-8")
    window, _downloads, _launches = automatic_window(qtbot, tmp_path, monkeypatch, updates.AUTOMATIC)
    texts = [label.text() for toast in window.toasts.toasts() for label in toast.findChildren(QLabel)]
    assert any("9.0.0 could not be installed (msiexec exit code 1603)" in text for text in texts)
    assert toast_button(window, "Show the log") is not None
    assert not (logs / update_install.RESULT_FILE).exists()
    window.update_controller.timer.stop()
    wait_for_background_work()


def test_an_update_the_person_does_not_restart_for_is_applied_when_the_app_quits_without_restarting(
        qtbot, tmp_path, monkeypatch):
    window, _downloads, launches = automatic_window(qtbot, tmp_path, monkeypatch, updates.AUTOMATIC)
    qtbot.waitUntil(lambda: toast_button(window, "Restart to update") is not None, timeout=5000)
    window.close()
    assert [is_restart for _plan, is_restart in launches] == [False]
    window.update_controller.timer.stop()
    wait_for_background_work()


def test_restarting_with_jobs_running_and_answering_no_keeps_the_app_and_applies_nothing(qtbot, tmp_path, monkeypatch):
    window, _downloads, launches = automatic_window(qtbot, tmp_path, monkeypatch, updates.AUTOMATIC)
    qtbot.waitUntil(lambda: toast_button(window, "Restart to update") is not None, timeout=5000)
    monkeypatch.setattr(window.queue, "has_active_jobs", lambda: True)
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *arguments: QMessageBox.StandardButton.No)
    click(qtbot, toast_button(window, "Restart to update"))
    assert window.isVisible() and launches == [] and not window.update_controller.is_restart_requested
    monkeypatch.setattr(window.queue, "has_active_jobs", lambda: False)
    window.update_controller.timer.stop()
    wait_for_background_work()


@pytest.mark.parametrize("mode, is_authentic", [(updates.NOTIFY, True), (updates.AUTOMATIC, False)])
def test_notify_only_and_an_unsigned_release_announce_the_update_without_downloading_it(
        qtbot, tmp_path, monkeypatch, mode, is_authentic):
    window, downloads, launches = automatic_window(qtbot, tmp_path, monkeypatch, mode, is_authentic)
    qtbot.waitUntil(lambda: toast_button(window, "Download") is not None, timeout=5000)
    assert downloads == [] and toast_button(window, "Restart to update") is None
    window.close()
    assert launches == []
    window.update_controller.timer.stop()
    wait_for_background_work()


def test_a_download_that_fails_falls_back_to_announcing_the_release(qtbot, tmp_path, monkeypatch):
    def fail(*arguments, **options):
        raise update_install.UpdateError("sha256 mismatch")

    window, _downloads, launches = automatic_window(qtbot, tmp_path, monkeypatch, updates.AUTOMATIC)
    monkeypatch.setattr(update_install, "download_update", fail)
    qtbot.waitUntil(lambda: toast_button(window, "Download") is not None, timeout=5000)
    assert toast_button(window, "Restart to update") is None and launches == []
    window.update_controller.timer.stop()
    wait_for_background_work()


def toast_texts(window) -> list[str]:
    return [label.text() for toast in window.toasts.toasts() for label in toast.findChildren(QLabel)]


@pytest.mark.parametrize("manager", ["apt", "dnf"])
def test_an_app_installed_by_the_package_manager_is_never_downloaded_and_says_that_the_system_updates_it(
        qtbot, tmp_path, monkeypatch, manager):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / update_install.SYSTEM_PACKAGE_MARKER).write_text(manager + "\n", encoding="utf-8")
    window, downloads, launches = automatic_window(qtbot, tmp_path, monkeypatch, updates.AUTOMATIC)
    qtbot.waitUntil(lambda: any("package manager updates it" in text for text in toast_texts(window)), timeout=5000)
    assert downloads == []
    assert toast_button(window, "Download") is None and toast_button(window, "Restart to update") is None
    window.close()
    assert launches == []
    window.update_controller.timer.stop()
    wait_for_background_work()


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
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=5000)
    assert asked_from and interface_thread not in asked_from and dialog.job is None
