"""The update flow with real clicks: the manual check in Settings, the card of a new version (Update, Skip this
version, Later), the download with its progress and its cancel, the restart notice, and installing automatically. The
network, the download and the installation are replaced; nothing is ever downloaded without a click unless the
"Install updates automatically" switch is on."""
from __future__ import annotations

import hashlib
import threading
import time

import pytest
from test_installed_app_e2e import make_window
from ui_clicks import click

from zapada.app import i18n, main_window, update_controller
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.ui.workers import wait_for_background_work
from zapada.app.update_state import UpdateState
from zapada.runtime import update_install, updates

PACKAGE = b"the new installer" * 50
PAGE = "https://example.invalid/page"


class OpenedUrls:
    """Replaces QDesktopServices: notes the addresses instead of opening a browser."""

    urls: list[str] = []

    @classmethod
    def openUrl(cls, url) -> bool:
        cls.urls.append(url.toString())
        return True


class Fakes:
    """What the replaced network does in one test: the release found, the downloads asked for and the installations
    that would have run."""

    running: list[Fakes] = []

    def __init__(self) -> None:
        Fakes.running.append(self)
        self.checks = 0
        self.downloads: list[updates.Update] = []
        self.launches: list[tuple] = []
        self.hold = threading.Event()
        self.is_slow = False


@pytest.fixture(autouse=True)
def release_slow_downloads(qtbot):
    """A test that fails while a slow download waits must not leave its thread waiting forever."""
    Fakes.running.clear()
    yield
    for fakes in Fakes.running:
        fakes.hold.set()


def wait_for(qtbot, condition, timeout: int = 15000) -> None:
    qtbot.waitUntil(condition, timeout=timeout)


def update_window(qtbot, tmp_path, monkeypatch, *, is_authentic: bool = True, notes: str = "### Fixed\n\n- A fix.",
                  is_check_automatic: bool = True, is_install_automatic: bool = False, skipped: str = "",
                  is_slow: bool = False, version: str = "9.0.0",
                  notes_by_language: dict[str, str] | None = None):
    """A bundled app that finds `version` whose download and installation are replaced. A slow download reports its
    progress and waits until it is cancelled or released."""
    monkeypatch.delenv(updates.NO_UPDATE_CHECK_ENV, raising=False)
    fakes = Fakes()
    fakes.is_slow = is_slow
    package = tmp_path / "Zapada-Studio-9.0.0-x86_64.AppImage"
    update = updates.Update(version, PAGE, "https://example.invalid/" + package.name, len(PACKAGE),
                            hashlib.sha256(PACKAGE).hexdigest(), is_authentic, notes, notes_by_language or {})

    def check():
        fakes.checks += 1
        return update

    def download(received, on_bytes=lambda done, total: None, *arguments, **options):
        fakes.downloads.append(received)
        total = len(PACKAGE)
        if fakes.is_slow:
            on_bytes(total // 4, total)
            deadline = time.monotonic() + 8
            while not fakes.hold.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
                on_bytes(total // 2, total)
        package.write_bytes(PACKAGE)
        on_bytes(total, total)
        return package

    OpenedUrls.urls = []
    monkeypatch.setattr(update_controller, "QDesktopServices", OpenedUrls)
    monkeypatch.setattr(update_controller, "FIRST_CHECK_MILLISECONDS", 10**9)
    monkeypatch.setattr(updates, "check_for_update", check)
    monkeypatch.setattr(update_install, "detect_target",
                        lambda: update_install.InstallTarget("appimage", tmp_path / "Zapada.AppImage"))
    monkeypatch.setattr(update_install, "download_update", download)
    monkeypatch.setattr(update_install, "launch",
                        lambda plan, is_restart, **options: fakes.launches.append((plan, is_restart)))
    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setattr(main_window.engine_setup, "setup_mode", lambda languages=(): None)
    monkeypatch.setattr(main_window.installers, "ensure_appimage_desktop_entry", lambda: False)
    window = make_window(qtbot, tmp_path, monkeypatch)
    window.settings.is_update_check_automatic = is_check_automatic
    window.settings.is_update_install_automatic = is_install_automatic
    window.settings.skipped_version = skipped
    window.start_installed_app_tasks()
    return window, fakes


def finish(window, fakes: Fakes) -> None:
    fakes.hold.set()
    window.update_controller.timer.stop()
    wait_for_background_work()


def card_of(qtbot, window):
    controller = window.update_controller
    wait_for(qtbot, lambda: controller.card is not None and controller.card.isVisible())
    return controller.card.panel


def test_a_new_version_is_announced_with_its_notes_and_nothing_is_downloaded(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.install_button.isVisible())
    assert "9.0.0" in panel.title_label.text() and "A fix." in panel.notes_view.toPlainText()
    assert panel.skip_button.isVisible() and panel.later_button.isVisible()
    assert fakes.downloads == [] and fakes.launches == []
    assert window.update_controller.state == UpdateState.AVAILABLE
    finish(window, fakes)


def test_the_link_of_the_notes_goes_to_the_release_page(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    assert PAGE in panel.notes_link.text()
    finish(window, fakes)


def test_update_downloads_with_progress_then_asks_to_restart_and_restart_now_closes_and_applies(
        qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_slow=True)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.install_button.isVisible())
    click(panel.install_button)
    wait_for(qtbot, lambda: window.update_controller.state == UpdateState.DOWNLOADING)
    wait_for(qtbot, lambda: "25%" in panel.detail_label.text() or "50%" in panel.detail_label.text())
    assert panel.cancel_button.isVisible() and not panel.install_button.isVisible()
    fakes.hold.set()
    wait_for(qtbot, lambda: panel.restart_button.isVisible())
    assert len(fakes.downloads) == 1 and fakes.launches == []
    monkeypatch.setattr(update_controller, "HANDOFF_MILLISECONDS", 300)
    click(panel.restart_button)
    wait_for(qtbot, lambda: not window.isVisible())
    (plan, is_restart), = fakes.launches
    assert is_restart is True and plan.package.read_bytes() == PACKAGE
    finish(window, fakes)


def test_cancel_stops_the_download_and_offers_the_update_again(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_slow=True)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.install_button.isVisible())
    click(panel.install_button)
    wait_for(qtbot, lambda: panel.cancel_button.isVisible() and "5" in panel.detail_label.text())
    click(panel.cancel_button)
    wait_for(qtbot, lambda: panel.install_button.isVisible())
    assert window.update_controller.state == UpdateState.AVAILABLE and window.update_controller.pending is None
    assert not panel.restart_button.isVisible() and fakes.launches == []
    finish(window, fakes)


def test_skip_this_version_is_remembered_and_a_later_version_asks_again(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.skip_button.isVisible())
    click(panel.skip_button)
    wait_for(qtbot, lambda: not window.update_controller.card.isVisible())
    assert window.settings.skipped_version == "9.0.0"
    window.update_controller.check()
    wait_for(qtbot, lambda: fakes.checks == 2 and window.update_controller.state == UpdateState.IDLE)
    assert not window.update_controller.card.isVisible()
    newer = updates.Update("9.1.0", PAGE, "https://example.invalid/Zapada-Studio-9.1.0-x86_64.AppImage", len(PACKAGE),
                           hashlib.sha256(PACKAGE).hexdigest(), True, "")
    monkeypatch.setattr(updates, "check_for_update", lambda: newer)
    window.update_controller.check()
    wait_for(qtbot, lambda: window.update_controller.card.isVisible())
    assert "9.1.0" in panel.title_label.text() and fakes.downloads == []
    finish(window, fakes)


def test_later_hides_the_card_keeps_the_version_and_asks_again_at_the_next_start(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.later_button.isVisible())
    click(panel.later_button)
    wait_for(qtbot, lambda: not window.update_controller.card.isVisible())
    assert window.settings.skipped_version == "" and fakes.downloads == []
    window.close()
    next_window, next_fakes = update_window(qtbot, tmp_path, monkeypatch)
    next_window.update_controller.check()
    next_panel = card_of(qtbot, next_window)
    assert "9.0.0" in next_panel.title_label.text()
    finish(next_window, next_fakes)
    finish(window, fakes)


def test_the_manual_check_in_settings_shows_each_result_in_place(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_check_automatic=False, skipped="9.0.0")
    dialog = SettingsDialog(window.settings, window, updater=window.update_controller)
    qtbot.addWidget(dialog)
    dialog.show()
    panel = dialog.update_panel
    assert fakes.checks == 0 and panel.check_button.isVisible() and not panel.later_button.isVisible()
    # A manual check reports the skipped version too.
    click(panel.check_button)
    wait_for(qtbot, lambda: panel.install_button.isVisible())
    assert "9.0.0" in panel.title_label.text() and fakes.checks == 1
    assert window.update_controller.card is None or not window.update_controller.card.isVisible()
    dialog.close()
    finish(window, fakes)


def test_the_settings_say_up_to_date_with_the_current_version_and_offer_a_retry_on_error(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_check_automatic=False)
    outcomes = [None, OSError("offline")]

    def check():
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(updates, "check_for_update", check)
    dialog = SettingsDialog(window.settings, window, updater=window.update_controller)
    qtbot.addWidget(dialog)
    dialog.show()
    panel = dialog.update_panel
    click(panel.check_button)
    wait_for(qtbot, lambda: "up to date" in panel.title_label.text())
    assert "version" in panel.subtitle_label.text()
    click(panel.check_button)
    wait_for(qtbot, lambda: "Could not check" in panel.title_label.text())
    assert panel.check_button.text() == "Try again"
    dialog.close()
    finish(window, fakes)


def test_with_automatic_checking_off_nothing_is_asked_until_the_person_asks(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_check_automatic=False)
    window.update_controller.check()
    wait_for_background_work()
    assert fakes.checks == 0
    window.update_controller.check_now()
    wait_for(qtbot, lambda: fakes.checks == 1)
    finish(window, fakes)


def test_the_environment_variable_turns_checking_off_and_disables_the_switches(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch)
    monkeypatch.setenv(updates.NO_UPDATE_CHECK_ENV, "1")
    window.update_controller.check()
    window.update_controller.check_now()
    wait_for_background_work()
    dialog = SettingsDialog(window.settings, window, updater=window.update_controller)
    qtbot.addWidget(dialog)
    assert fakes.checks == 0
    assert not dialog.check_updates_switch.isEnabled() and not dialog.install_updates_switch.isEnabled()
    assert not dialog.check_updates_switch.isChecked()
    finish(window, fakes)


def test_the_switches_in_settings_are_saved_and_installing_by_itself_is_off_by_default(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch)
    dialog = SettingsDialog(window.settings, window, updater=window.update_controller)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.check_updates_switch.isChecked() and not dialog.install_updates_switch.isChecked()
    click(dialog.check_updates_switch)
    click(dialog.install_updates_switch)
    dialog.save()
    assert not window.settings.is_update_check_automatic and window.settings.is_update_install_automatic
    dialog.close()
    finish(window, fakes)


def test_installing_automatically_is_turned_on_in_settings_and_only_the_restart_notice_appears(
        qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch)
    dialog = SettingsDialog(window.settings, window, updater=window.update_controller)
    qtbot.addWidget(dialog)
    dialog.show()
    click(dialog.install_updates_switch)
    dialog.save()
    dialog.close()
    window.update_controller.check()
    wait_for(qtbot, lambda: window.update_controller.state == UpdateState.READY)
    panel = card_of(qtbot, window)
    assert len(fakes.downloads) == 1 and panel.restart_button.isVisible() and panel.later_button.isVisible()
    assert not panel.install_button.isVisible() and not panel.skip_button.isVisible()
    assert fakes.launches == []
    states = []
    window.update_controller.state_changed.connect(lambda: states.append(window.update_controller.state))
    monkeypatch.setattr(update_controller, "HANDOFF_MILLISECONDS", 300)
    click(panel.restart_button)
    wait_for(qtbot, lambda: not window.isVisible())
    assert [is_restart for _plan, is_restart in fakes.launches] == [True]
    finish(window, fakes)


def test_installing_automatically_never_shows_the_announcement_while_it_downloads(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_install_automatic=True, is_slow=True)
    window.update_controller.check()
    wait_for(qtbot, lambda: window.update_controller.state == UpdateState.DOWNLOADING)
    qtbot.wait(150)
    assert window.update_controller.card is None or not window.update_controller.card.isVisible()
    fakes.hold.set()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.restart_button.isVisible())
    finish(window, fakes)


def test_installing_automatically_leaves_a_skipped_version_alone_until_a_newer_one_appears(
        qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_install_automatic=True, skipped="9.0.0")
    window.update_controller.check()
    wait_for(qtbot, lambda: fakes.checks == 1 and window.update_controller.state == UpdateState.IDLE)
    assert fakes.downloads == [] and window.update_controller.card is None
    window.settings.skipped_version = "8.0.0"
    window.update_controller.check()
    wait_for(qtbot, lambda: window.update_controller.state == UpdateState.READY)
    assert len(fakes.downloads) == 1
    finish(window, fakes)


def test_a_failed_automatic_installation_falls_back_to_announcing_the_release(qtbot, tmp_path, monkeypatch):
    def fail(*arguments, **options):
        raise update_install.UpdateError("sha256 mismatch")

    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_install_automatic=True)
    monkeypatch.setattr(update_install, "download_update", fail)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.install_button.isVisible())
    assert window.update_controller.state == UpdateState.AVAILABLE and fakes.launches == []
    finish(window, fakes)


def test_a_failed_download_started_by_the_person_offers_to_try_again(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.install_button.isVisible())

    def fail(*arguments, **options):
        raise update_install.UpdateError("sha256 mismatch")

    monkeypatch.setattr(update_install, "download_update", fail)
    click(panel.install_button)
    wait_for(qtbot, lambda: window.update_controller.state == UpdateState.DOWNLOAD_FAILED)
    assert panel.install_button.text() == "Try again" and panel.install_button.isVisible()
    finish(window, fakes)


def test_an_unsigned_release_only_offers_its_page_and_never_downloads(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_authentic=False, is_install_automatic=True)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.install_button.isVisible())
    assert panel.install_button.text() == "Download" and fakes.downloads == []
    click(panel.install_button)
    assert OpenedUrls.urls == [PAGE] and fakes.downloads == []
    finish(window, fakes)


@pytest.mark.parametrize("manager", ["apt", "dnf"])
def test_an_app_installed_by_the_package_manager_is_only_announced(qtbot, tmp_path, monkeypatch, manager):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / update_install.SYSTEM_PACKAGE_MARKER).write_text(manager + "\n", encoding="utf-8")
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_install_automatic=True)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.skip_button.isVisible())
    assert "package manager updates it" in panel.subtitle_label.text()
    assert not panel.install_button.isVisible() and fakes.downloads == []
    window.close()
    assert fakes.launches == []
    finish(window, fakes)


def test_an_installer_that_fails_the_check_is_explained_and_nothing_is_closed(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_install_automatic=True)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.restart_button.isVisible())
    window.update_controller.pending[1].package.write_bytes(b"corrupted")
    click(panel.restart_button)
    dialog = window.update_controller.dialog
    # Shown is not yet clickable: the dialog fits its height to the new content in two layout passes, and in between
    # the button row has no height (on macOS the click landed there and the button took it as a miss).
    wait_for(qtbot, lambda: dialog.close_button.isVisible()
             and dialog.close_button.height() == dialog.close_button.sizeHint().height())
    assert "did not pass the check" in dialog.message_label.text() and window.update_controller.pending is None
    click(dialog.close_button)
    wait_for(qtbot, lambda: not dialog.isVisible())
    assert window.isVisible() and fakes.launches == []
    finish(window, fakes)


def test_the_restart_dialog_can_be_cancelled_and_keeps_the_app_open(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_install_automatic=True)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.restart_button.isVisible())
    monkeypatch.setattr(update_controller, "HANDOFF_MILLISECONDS", 60_000)
    click(panel.restart_button)
    dialog = window.update_controller.dialog
    wait_for(qtbot, lambda: "will close now" in dialog.message_label.text())
    window.update_controller.cancel_restart()
    assert not dialog.isVisible() and window.update_controller.dialog is None
    qtbot.wait(100)
    assert window.isVisible() and fakes.launches == []
    finish(window, fakes)


def test_an_update_the_person_does_not_restart_for_is_applied_when_the_app_quits(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_install_automatic=True)
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.restart_button.isVisible())
    click(panel.later_button)
    wait_for(qtbot, lambda: not window.update_controller.card.isVisible())
    window.close()
    assert [is_restart for _plan, is_restart in fakes.launches] == [False]
    finish(window, fakes)


def test_a_failed_update_is_told_at_the_next_start_with_its_log(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QLabel

    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setenv("ZAPADA_LOGS_DIR", str(logs))
    (logs / update_install.RESULT_FILE).write_text(
        '{"status": "failed", "version": "9.0.0", "reason": "msiexec exit code 1603", "log": "' +
        str(logs / "update-x.log").replace("\\", "/") + '"}', encoding="utf-8")
    window, fakes = update_window(qtbot, tmp_path, monkeypatch)
    texts = [label.text() for toast in window.toasts.toasts() for label in toast.findChildren(QLabel)]
    assert any("9.0.0 could not be installed (msiexec exit code 1603)" in text for text in texts)
    assert not (logs / update_install.RESULT_FILE).exists()
    finish(window, fakes)


def test_the_command_palette_entry_checks_and_shows_the_card(qtbot, tmp_path, monkeypatch):
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, is_check_automatic=False)
    window.actions_by_id["check_for_updates"].trigger()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.install_button.isVisible())
    assert fakes.checks == 1
    finish(window, fakes)


@pytest.fixture
def english_again():
    yield
    i18n.install_language("en")


def test_the_notice_shows_the_notes_in_the_language_of_the_app_and_english_without_them(
        qtbot, tmp_path, monkeypatch, english_again):
    translated = {"es": "### Corregido\n\n- Un arreglo."}
    window, fakes = update_window(qtbot, tmp_path, monkeypatch, notes_by_language=translated)
    assert i18n.install_language("es")
    window.update_controller.check()
    panel = card_of(qtbot, window)
    wait_for(qtbot, lambda: panel.install_button.isVisible())
    assert "Un arreglo." in panel.notes_view.toPlainText() and "A fix." not in panel.notes_view.toPlainText()
    assert i18n.install_language("de")
    wait_for(qtbot, lambda: "A fix." in panel.notes_view.toPlainText())
    assert "Un arreglo." not in panel.notes_view.toPlainText()
    assert i18n.install_language("es")
    wait_for(qtbot, lambda: "Un arreglo." in panel.notes_view.toPlainText())
    assert panel.install_button.isVisible() and fakes.downloads == []
    finish(window, fakes)
