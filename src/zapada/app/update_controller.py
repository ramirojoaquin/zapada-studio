"""The app's own updates: once a day (and shortly after starting) it looks for a newer release and, depending on the
"Updates" setting, announces it (Notify only) or downloads its installer in the background and offers "Restart to
update" (Automatic). An update the person does not restart for is applied when the app quits.

An update is only installed when the installation can be replaced (`update_install.detect_target`) and its `latest.json`
signature is valid; otherwise it is announced with a "Download" button that opens the release page. An app installed
from a .deb or .rpm is only announced, without button: the system package manager updates it."""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QWidget

from zapada.app.dialogs.update_dialog import ReleaseNotesDialog, UpdateDialog
from zapada.app.ui.toasts import ToastHost
from zapada.app.ui.workers import LatestTask
from zapada.runtime import update_install, updates

logger = logging.getLogger(__name__)

FIRST_CHECK_MILLISECONDS = 10_000
# How long the window that says what happens next stays before the app closes: enough to read its first line.
HANDOFF_MILLISECONDS = 2_500


class UpdateController(QObject):
    """Owns the check, the download and the pending installation of one window."""

    # The person asked to restart: the window closes (asking about unfinished jobs first) and `apply_on_quit` runs.
    restart_requested = Signal()

    def __init__(self, toasts: ToastHost, get_mode: Callable[[], str], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.toasts = toasts
        self.get_mode = get_mode
        self.pending: tuple[updates.Update, update_install.UpdatePlan] | None = None
        self.is_restart_requested = False
        self.check_task = LatestTask("look for a new Zapada Studio release", self)
        self.check_task.finished.connect(self._on_checked)
        self.check_task.failed.connect(lambda message: logger.warning("Update check failed: %s", message))
        self.download_task = LatestTask("download the new Zapada Studio", self)
        self.download_task.finished.connect(self._on_downloaded)
        self.download_task.failed.connect(self._on_download_failed)
        self.verify_task = LatestTask("check the downloaded Zapada Studio installer", self)
        self.verify_task.finished.connect(self._on_verified)
        self.verify_task.failed.connect(self._on_verify_failed)
        self.dialog: UpdateDialog | None = None
        self.notes_dialog: ReleaseNotesDialog | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(updates.CHECK_INTERVAL_SECONDS * 1000)
        self.timer.timeout.connect(self.check)
        self._announced_version = ""
        self._last_update: updates.Update | None = None

    def start(self) -> None:
        self.report_previous_failure()
        self.timer.start()
        QTimer.singleShot(FIRST_CHECK_MILLISECONDS, self, self.check)

    def check(self) -> None:
        """Asks for the latest release unless the setting or ZAPADA_NO_UPDATE_CHECK turned the check off or an update
        is already on its way. The daily timer keeps running, so changing the setting needs no restart."""
        if self.get_mode() == updates.OFF or not updates.is_update_check_allowed():
            return
        if self.pending is not None or self.download_task.is_running:
            return
        self.check_task.start(updates.check_for_update)

    def _on_checked(self, update: updates.Update | None) -> None:
        if update is None:
            return
        self._last_update = update
        if update_install.system_package_manager() is not None:
            self._announce_system_package(update)
            return
        target = update_install.detect_target()
        if self.get_mode() == updates.AUTOMATIC and update.is_authentic and target is not None:
            self.toasts.show_message(
                self.tr("Downloading Zapada Studio {version} in the background.").format(version=update.version),
                "info")
            self.download_task.start(self._download, update, target)
            return
        self._announce(update)

    @staticmethod
    def _download(update: updates.Update, target: update_install.InstallTarget) -> tuple:
        package = update_install.download_update(update)
        return update, update_install.plan_for(target, package, update.version)

    def _on_downloaded(self, result: tuple) -> None:
        update, plan = result
        self.pending = (update, plan)
        toast = self.toasts.show_message(
            self.tr("Zapada Studio {version} is ready to install.").format(version=update.version), "info",
            self.tr("Restart to update"), self.restart, self._notes_actions(update))
        toast.keep_open()

    def _on_download_failed(self, message: str) -> None:
        logger.warning("The update could not be downloaded: %s", message)
        if self._last_update is not None:
            self._announce(self._last_update)

    def _announce(self, update: updates.Update) -> None:
        if update.version == self._announced_version:
            return
        self._announced_version = update.version
        toast = self.toasts.show_message(
            self.tr("Zapada Studio {version} is available.").format(version=update.version), "info",
            self.tr("Download"), lambda: QDesktopServices.openUrl(QUrl(update.page)), self._notes_actions(update))
        toast.keep_open()

    def _notes_actions(self, update: updates.Update) -> list[tuple[str, Callable[[], None]]]:
        """The "What's new" button of a notice, only when the release brought notes."""
        if not update.notes:
            return []
        return [(self.tr("What's new"), lambda: self.show_notes(update))]

    def show_notes(self, update: updates.Update) -> None:
        parent = self.parent()
        self.notes_dialog = ReleaseNotesDialog(update.version, update.notes,
                                               parent if isinstance(parent, QWidget) else None)
        self.notes_dialog.show()

    def _announce_system_package(self, update: updates.Update) -> None:
        if update.version == self._announced_version:
            return
        self._announced_version = update.version
        self.toasts.show_message(
            self.tr("Zapada Studio {version} is available. Your system's package manager updates it.").format(
                version=update.version), "info").keep_open()

    def restart(self) -> None:
        """"Restart to update": the downloaded installer is checked with a window that says so, then the window says
        what happens next and the app closes (`restart_requested`)."""
        if self.pending is None or self.verify_task.is_running:
            return
        update, plan = self.pending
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
        if self._last_update is not None:
            self._announce(self._last_update)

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
        """Replaces the installation now that the app is quitting, starting it again if "Restart to update" was
        clicked. A package that no longer matches the release, or the setting changed away from Automatic, applies
        nothing."""
        if self.pending is None or self.get_mode() != updates.AUTOMATIC:
            return
        update, plan = self.pending
        try:
            update_install.verify_package(plan.package, update)
            update_install.launch(plan, self.is_restart_requested, notice=(
                "Zapada Studio", self.tr("Installing the update. Zapada Studio opens again when it finishes.")))
        except (update_install.UpdateError, OSError) as error:
            logger.error("The update %s was not applied: %s", update.version, error)
        self.pending = None
