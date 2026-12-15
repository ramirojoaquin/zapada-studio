"""The app's own updates. The installed app looks for a newer release when it starts and once a day (the "Check for
updates automatically" setting) or when the person asks, and only ever tells: nothing is downloaded until the person
chooses "Update" in the update card (version, what is new, a link to the full notes), except when they turned on
"Install updates automatically", which downloads and installs a release in the background and then asks to restart.
"Skip this version" is remembered (later releases ask again) and "Later" asks again at the next start.

An update is only installed when the installation can be replaced (`update_install.detect_target`) and its `latest.json`
signature is valid; otherwise the card offers "Download", which opens the release page. An app installed from a .deb or
.rpm is only announced: the system package manager updates it. An update the person does not restart for is applied
when the app quits."""
from __future__ import annotations

import logging
import threading
import time
import weakref
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QWidget

from zapada.app.dialogs.update_dialog import UpdateDialog
from zapada.app.dialogs.update_panel import UpdateCard
from zapada.app.settings import AppSettings
from zapada.app.ui.toasts import ToastHost
from zapada.app.ui.workers import LatestTask, post_to_main_thread
from zapada.app.update_state import INSTALL_BY_APP, INSTALL_BY_PAGE, INSTALL_BY_SYSTEM, UpdateState
from zapada.runtime import update_install, updates
from zapada.runtime.transfer_meter import TransferMeter

logger = logging.getLogger(__name__)

FIRST_CHECK_MILLISECONDS = 10_000
# How long the window that says what happens next stays before the app closes: enough to read its first line.
HANDOFF_MILLISECONDS = 2_500
# The download reports every block; the interface hears of it at most this often.
PROGRESS_SECONDS = 0.1


def _progress_reporter(method_ref: weakref.WeakMethod, cancelled: threading.Event) -> Callable[[int, int], None]:
    """The callback the download calls from its threads: it stops the download when it was cancelled and hands the
    figures to the interface thread, without holding any Qt object."""
    last = [0.0]

    def report(done: int, total: int) -> None:
        if cancelled.is_set():
            raise update_install.UpdateError("the download was cancelled")
        now = time.monotonic()
        if now - last[0] >= PROGRESS_SECONDS or done >= total:
            last[0] = now
            post_to_main_thread(method_ref, done, total)

    return report


def _download(update: updates.Update, target: update_install.InstallTarget,
              report: Callable[[int, int], None]) -> tuple:
    package = update_install.download_update(update, report)
    return update, update_install.plan_for(target, package, update.version)


class UpdateController(QObject):
    """Owns the check, the download and the pending installation of one window, and the card that shows them."""

    # The person asked to restart: the window closes (asking about unfinished jobs first) and `apply_on_quit` runs.
    restart_requested = Signal()
    state_changed = Signal()
    progress_changed = Signal()

    def __init__(self, toasts: ToastHost, settings: AppSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.toasts = toasts
        self.settings = settings
        self.state = UpdateState.IDLE
        self.update: updates.Update | None = None
        self.install_kind = INSTALL_BY_APP
        self.meter = TransferMeter()
        self.pending: tuple[updates.Update, update_install.UpdatePlan] | None = None
        self.is_restart_requested = False
        self.check_task = LatestTask("look for a new Zapada Studio release", self)
        self.check_task.finished.connect(self._on_checked)
        self.check_task.failed.connect(self._on_check_failed)
        self.download_task = LatestTask("download the new Zapada Studio", self)
        self.download_task.finished.connect(self._on_downloaded)
        self.download_task.failed.connect(self._on_download_failed)
        self.verify_task = LatestTask("check the downloaded Zapada Studio installer", self)
        self.verify_task.finished.connect(self._on_verified)
        self.verify_task.failed.connect(self._on_verify_failed)
        self.dialog: UpdateDialog | None = None
        self.card: UpdateCard | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(updates.CHECK_INTERVAL_SECONDS * 1000)
        self.timer.timeout.connect(self.check)
        self._announced_version = ""
        self._is_manual = False
        self._is_silent = False
        self._is_card_wanted = False
        self._target: update_install.InstallTarget | None = None
        self._cancelled = threading.Event()

    def start(self) -> None:
        self.report_previous_failure()
        self.timer.start()
        QTimer.singleShot(FIRST_CHECK_MILLISECONDS, self, self.check)

    def is_check_allowed(self) -> bool:
        return updates.is_update_check_allowed()

    def check(self) -> None:
        """The automatic check: asks for the latest release unless the setting or ZAPADA_NO_UPDATE_CHECK turned it off
        or an update is already on its way. The daily timer keeps running, so changing the setting needs no restart."""
        if not self.settings.is_update_check_automatic or not self.is_check_allowed():
            return
        if self.state in (UpdateState.CHECKING, UpdateState.DOWNLOADING, UpdateState.READY):
            return
        self._begin_check(is_manual=False)

    def check_now(self, show_card: bool = True) -> None:
        """The check the person asked for (Settings, the command palette): its result is always shown, in the card
        or in the Settings block that asked."""
        if not self.is_check_allowed():
            return
        if show_card:
            self._is_card_wanted = True
        if self.state in (UpdateState.CHECKING, UpdateState.DOWNLOADING, UpdateState.READY):
            self._is_manual = self._is_manual or self.state == UpdateState.CHECKING
            self._sync_card()
            return
        self._begin_check(is_manual=True)

    def _begin_check(self, is_manual: bool) -> None:
        self._is_manual = is_manual
        self._set_state(UpdateState.CHECKING)
        self.check_task.start(updates.check_for_update)

    def _on_check_failed(self, message: str) -> None:
        logger.warning("Update check failed: %s", message)
        self._set_state(UpdateState.CHECK_FAILED if self._is_manual else UpdateState.IDLE)

    def _on_checked(self, update: updates.Update | None) -> None:
        if update is None:
            self._set_state(UpdateState.UP_TO_DATE)
            return
        self.update = update
        target = update_install.detect_target()
        if update_install.system_package_manager() is not None:
            self.install_kind = INSTALL_BY_SYSTEM
        elif update.is_authentic and target is not None:
            self.install_kind = INSTALL_BY_APP
        else:
            self.install_kind = INSTALL_BY_PAGE
        self._target = target
        decision = updates.decide(update, self.settings.skipped_version, self._is_manual,
                                  self.settings.is_update_install_automatic, self.install_kind == INSTALL_BY_APP)
        if decision == updates.IGNORE:
            self._set_state(UpdateState.IDLE)
        elif decision == updates.INSTALL:
            self._is_silent = True
            self._download_update()
        else:
            self._announce(update)

    def _announce(self, update: updates.Update) -> None:
        """Shows the card with the new version, once per version and session. A manual check shows it where the
        person asked (`check_now`)."""
        if not self._is_manual and update.version != self._announced_version:
            self._is_card_wanted = True
        self._announced_version = update.version
        self._set_state(UpdateState.AVAILABLE)

    def start_update(self, show_card: bool = True) -> None:
        """"Update" (or "Try again"): the person chose to download and install this release; one that cannot install
        itself opens its page instead."""
        if self.update is None or self.state not in (UpdateState.AVAILABLE, UpdateState.DOWNLOAD_FAILED):
            return
        if self.install_kind == INSTALL_BY_PAGE:
            QDesktopServices.openUrl(QUrl(self.update.page))
            self.later()
            return
        self._is_silent = False
        self._is_card_wanted = show_card and self._is_card_wanted
        self._download_update()

    def _download_update(self) -> None:
        if self.update is None or self._target is None:
            return
        self._cancelled = threading.Event()
        self.meter = TransferMeter()
        self._set_state(UpdateState.DOWNLOADING)
        report = _progress_reporter(weakref.WeakMethod(self._on_progress), self._cancelled)
        self.download_task.start(_download, self.update, self._target, report)

    def _on_progress(self, done: int, total: int) -> None:
        if self.state != UpdateState.DOWNLOADING:
            return
        self.meter.update(done, total)
        self.progress_changed.emit()

    def cancel_download(self) -> None:
        if self.state != UpdateState.DOWNLOADING:
            return
        self._cancelled.set()
        self.download_task.cancel()
        self._is_silent = False
        self._set_state(UpdateState.AVAILABLE)

    def _on_downloaded(self, result: tuple) -> None:
        update, plan = result
        self.pending = (update, plan)
        if self._is_silent:
            self._is_card_wanted = True
        self._set_state(UpdateState.READY)

    def _on_download_failed(self, message: str) -> None:
        logger.warning("The update could not be downloaded: %s", message)
        if self._is_silent and self.update is not None:
            self._is_silent = False
            self._announce(self.update)
            return
        self._set_state(UpdateState.DOWNLOAD_FAILED)

    def skip_version(self) -> None:
        """"Skip this version": it is never offered again by the automatic check; a later release asks."""
        if self.update is not None:
            self.settings.skipped_version = self.update.version
            self.settings.store.sync()
        self._is_card_wanted = False
        self._set_state(UpdateState.IDLE)

    def later(self) -> None:
        """"Later": the card goes away; the next start asks again (a downloaded update installs when the app quits)."""
        self._is_card_wanted = False
        self._sync_card()

    def dismiss(self) -> None:
        self._is_card_wanted = False
        self._sync_card()

    def _set_state(self, state: UpdateState) -> None:
        self.state = state
        self.state_changed.emit()
        self._sync_card()

    def _sync_card(self) -> None:
        if not self._is_card_wanted:
            if self.card is not None:
                self.card.hide()
            return
        if self.card is None:
            parent = self.parent()
            self.card = UpdateCard(self, parent if isinstance(parent, QWidget) else None)
        if not self.card.isVisible():
            self.card.show()
        self.card.raise_()

    def restart(self) -> None:
        """"Restart now": the downloaded installer is checked with a window that says so, then the window says what
        happens next and the app closes (`restart_requested`)."""
        if self.pending is None or self.verify_task.is_running:
            return
        update, plan = self.pending
        self.dismiss()
        parent = self.parent()
        self.dialog = UpdateDialog(update.version, parent if isinstance(parent, QWidget) else None)
        self.dialog.rejected.connect(self._on_dialog_rejected)
        self.dialog.show()
        self.verify_task.start(update_install.verify_package, plan.package, update)

    def _on_verified(self, _result: object) -> None:
        if self.dialog is None:
            return
        self.is_restart_requested = True
        self.dialog.show_handoff()
        QTimer.singleShot(HANDOFF_MILLISECONDS, self, self._close_for_update)

    def _close_for_update(self) -> None:
        if self.dialog is not None and self.is_restart_requested:
            self.restart_requested.emit()

    def _on_verify_failed(self, message: str) -> None:
        logger.error("The downloaded update did not pass the check: %s", message)
        self.pending = None
        if self.dialog is not None:
            self.dialog.show_failure()
        self._is_card_wanted = True
        self._set_state(UpdateState.AVAILABLE)

    def _on_dialog_rejected(self) -> None:
        self.verify_task.cancel()
        self.is_restart_requested = False
        self.dialog = None

    def cancel_restart(self) -> None:
        """The window did not close (the person kept the jobs running): the app stays open."""
        self.is_restart_requested = False
        if self.dialog is not None:
            self.dialog.done(QDialog.DialogCode.Rejected)

    def report_previous_failure(self) -> None:
        """Tells, once, that the last update did not install (the script recorded it) and where its log is."""
        failure = update_install.take_failure()
        if failure is None:
            return
        logger.error("The last update (%s) did not install: %s", failure.version, failure.reason)
        log = failure.log
        text = self.tr("The update to Zapada Studio {version} could not be installed ({reason}). You are still on the "
                       "previous version.").format(version=failure.version or "?", reason=failure.reason)
        actions = [(self.tr("Show the log"), lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(log))))] \
            if log is not None else []
        self.toasts.show_message(text, "error", actions=actions).keep_open()

    def apply_on_quit(self) -> None:
        """Replaces the installation now that the app is quitting, starting it again if "Restart now" was clicked.
        A package that no longer matches the release applies nothing."""
        if self.pending is None:
            return
        update, plan = self.pending
        try:
            update_install.verify_package(plan.package, update)
            update_install.launch(plan, self.is_restart_requested, notice=(
                "Zapada Studio", self.tr("Installing the update. Zapada Studio opens again when it finishes.")))
        except (update_install.UpdateError, OSError) as error:
            logger.error("The update %s was not applied: %s", update.version, error)
        self.pending = None
