"""Ventana principal: encabezado, biblioteca, vista de obra, trabajos y avisos; todas las acciones salen de
shortcuts.py (atajos, botones del encabezado, paleta de comandos y ayuda)."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QDockWidget, QFileDialog, QFrame, QHBoxLayout, QMainWindow, QMessageBox, QStackedWidget,
    QToolButton, QVBoxLayout, QWidget,
)

from piano_lab import library
from piano_lab.app import theme
from piano_lab.app.command_palette import CommandPalette
from piano_lab.app.controls import BadgeButton, ElidedLabel, IconButton
from piano_lab.app.help_dialog import HelpDialog
from piano_lab.app.i18n import install_language
from piano_lab.app.icons import icon
from piano_lab.app.jobs import JobQueue, JobStatus, pipeline_label, pipeline_steps
from piano_lab.app.jobs_panel import JobsPanel
from piano_lab.app.library_view import LibraryView, NewWorkDialog, NewWorkRequest, PipelineDialog
from piano_lab.app.settings import AppSettings, SettingsDialog
from piano_lab.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID, tooltip_for, translated
from piano_lab.app.toasts import ToastHost
from piano_lab.app.work_loader import shutdown_process_pool, start_process_pool
from piano_lab.app.work_view import WorkView
from piano_lab.app.workers import wait_for_background_work

GLOBAL_ACTIONS = {"toggle_jobs", "show_help", "quit", "reload_sources", "show_library", "new_from_url",
                  "open_local", "command_palette", "show_settings"}
HEADER_PART_ACTIONS = ("toggle_video", "toggle_keyboard", "toggle_roll", "toggle_sidebar")

logger = logging.getLogger(__name__)


class HeaderBar(QFrame):
    """Barra superior: volver, título de la obra, partes visibles, pantalla completa, trabajos, paleta y ajustes."""

    def __init__(self, actions: dict[str, QAction], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HeaderBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(theme.HEADER_HEIGHT)
        self.back_button = self._action_button(actions["show_library"])
        self.title_label = ElidedLabel("PianoLab")
        self.title_label.setObjectName("HeaderTitle")
        self.part_buttons = [self._action_button(actions[action_id]) for action_id in HEADER_PART_ACTIONS]
        self.fullscreen_button = self._action_button(actions["toggle_fullscreen"])
        self.jobs_button = BadgeButton("ph.queue", tooltip_for(SHORTCUTS_BY_ID["toggle_jobs"]))
        self.jobs_button.clicked.connect(actions["toggle_jobs"].trigger)
        self.palette_button = self._action_button(actions["command_palette"])
        self.settings_button = self._action_button(actions["show_settings"])
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, 0, theme.SPACE_2, 0)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.back_button)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(self.title_label, 1)
        self.work_controls = QWidget()
        work_layout = QHBoxLayout(self.work_controls)
        work_layout.setContentsMargins(0, 0, 0, 0)
        work_layout.setSpacing(theme.SPACE_1)
        for button in self.part_buttons:
            work_layout.addWidget(button)
        work_layout.addSpacing(theme.SPACE_2)
        work_layout.addWidget(self.fullscreen_button)
        layout.addWidget(self.work_controls)
        layout.addSpacing(theme.SPACE_3)
        for button in (self.jobs_button, self.palette_button, self.settings_button):
            layout.addWidget(button)

    @staticmethod
    def _action_button(action: QAction) -> QToolButton:
        button = IconButton()
        button.setDefaultAction(action)
        return button

    def set_work_mode(self, is_work: bool, title: str = "PianoLab") -> None:
        self.back_button.setVisible(is_work)
        self.work_controls.setVisible(is_work)
        self.title_label.setText(title)
        self.title_label.update()


class MainWindow(QMainWindow):
    restart_requested = Signal()

    def __init__(self, settings: AppSettings | None = None) -> None:
        super().__init__()
        self.settings = settings or AppSettings()
        self.setWindowTitle("PianoLab")
        self.resize(1500, 900)
        self.queue = JobQueue(self)
        self.library_view = LibraryView()
        self.work_view = WorkView(self.queue, self.settings)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.library_view)
        self.stack.addWidget(self.work_view)
        self.fetch_requests: dict[int, NewWorkRequest] = {}
        self.fetch_targets: dict[int, Path] = {}
        self._build_actions()
        self.header = HeaderBar(self.actions_by_id)
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        central_layout.addWidget(self.header)
        central_layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.jobs_panel = JobsPanel(self.queue)
        self.jobs_dock = QDockWidget(self.tr("Jobs"), self)
        self.jobs_dock.setObjectName("JobsDock")
        self.jobs_dock.setWidget(self.jobs_panel)
        self.jobs_dock.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.jobs_dock)
        self.jobs_dock.hide()
        self.toasts = ToastHost(self)
        self._connect_signals()
        self.show_library()

    def _build_actions(self) -> None:
        callbacks = {
            **self.work_view.callbacks(),
            "toggle_jobs": self.toggle_jobs,
            "show_library": self.show_library,
            "new_from_url": self.start_new_from_url,
            "open_local": self.start_open_local,
            "command_palette": self.show_palette,
            "show_settings": self.show_settings,
            "show_help": lambda: HelpDialog(self).exec(),
            "quit": self.close,
        }
        self.actions_by_id: dict[str, QAction] = {}
        for spec in SHORTCUTS:
            action = QAction(icon(spec.icon), translated(spec.label), self)
            action.setToolTip(tooltip_for(spec))
            action.setShortcuts([QKeySequence(keys) for keys in spec.keys])
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            action.setCheckable(spec.is_checkable)
            action.triggered.connect(self._guard(spec.action_id, callbacks[spec.action_id]))
            self.addAction(action)
            self.actions_by_id[spec.action_id] = action

    def _guard(self, action_id: str, callback):
        def run_action() -> None:
            if action_id == "reload_sources" and self.stack.currentWidget() is self.library_view:
                self.library_view.refresh()
                return
            if action_id == "exit_fullscreen" and not self.work_view.is_fullscreen:
                return
            callback()
            self.sync_checked_actions()

        return run_action

    def _connect_signals(self) -> None:
        self.library_view.open_requested.connect(self.open_work)
        self.library_view.new_from_url_requested.connect(self.start_new_from_url)
        self.library_view.open_local_requested.connect(self.start_open_local)
        self.library_view.url_dropped.connect(lambda url: self._ask_new_work(is_url=True, source=url))
        self.library_view.file_dropped.connect(lambda path: self._ask_new_work(is_url=False, source=path))
        self.library_view.jobs_requested.connect(self.toggle_jobs)
        self.work_view.library_requested.connect(self.show_library)
        self.work_view.jobs_requested.connect(self.jobs_dock.show)
        self.work_view.message_posted.connect(self.toasts.show_message)
        self.library_view.message_posted.connect(self.toasts.show_message)
        self.work_view.work_converted.connect(self.open_work)
        self.work_view.title_changed.connect(self._on_title_changed)
        self.work_view.fullscreen_requested.connect(self.set_fullscreen)
        self.work_view.state_changed.connect(self.sync_checked_actions)
        self.queue.job_finished.connect(self._on_job_finished)
        self.queue.job_changed.connect(lambda _job: self._update_jobs_badge())

    def sync_checked_actions(self) -> None:
        for action_id, action in self.actions_by_id.items():
            state = self.work_view.checked_state(action_id)
            if state is not None and action.isCheckable():
                action.blockSignals(True)
                action.setChecked(state)
                action.blockSignals(False)

    def _update_jobs_badge(self) -> None:
        active = [job for job in self.queue.jobs if job.status in (JobStatus.QUEUED, JobStatus.RUNNING)]
        has_failed = any(job.status == JobStatus.FAILED for job in self.queue.jobs)
        self.header.jobs_button.set_count(len(active), theme.DANGER if has_failed and not active else None)

    def _update_action_state(self) -> None:
        """En la biblioteca solo valen los atajos globales: las flechas y Espacio quedan para la grilla."""
        is_work = self.stack.currentWidget() is self.work_view
        for action_id, action in self.actions_by_id.items():
            action.setEnabled(is_work or action_id in GLOBAL_ACTIONS)

    def _on_title_changed(self, title: str) -> None:
        self.header.set_work_mode(True, title)
        self.setWindowTitle(f"{title} - PianoLab")

    def toggle_jobs(self) -> None:
        self.jobs_dock.setVisible(not self.jobs_dock.isVisible())

    def show_palette(self) -> None:
        palette = CommandPalette(self.actions_by_id, self)
        palette.place_over(self)
        if palette.exec() == CommandPalette.DialogCode.Accepted and palette.chosen is not None:
            palette.chosen.trigger()

    def show_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() != SettingsDialog.DialogCode.Accepted:
            return
        has_language_changed = dialog.save()
        self.work_view.set_keyboard_placement(self.settings.fullscreen_keyboard)
        if not has_language_changed:
            self.toasts.show_message(self.tr("Settings saved."), "success")
            return
        box = QMessageBox(QMessageBox.Icon.Question, self.tr("Language"),
                          self.tr("The new language applies after restarting PianoLab."), parent=self)
        restart = box.addButton(self.tr("Restart now"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(self.tr("Later"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is restart:
            self.restart()

    def restart(self) -> None:
        """Reabre la app con los mismos argumentos y, si había una obra abierta, vuelve a ella."""
        if self.queue.has_active_jobs():
            QMessageBox.warning(self, self.tr("Restart"), self.tr("There are jobs in progress: restart when they finish."))
            return
        if self.work_view.paths is not None:
            self.settings.request_reopen()
        self.work_view.shutdown()
        if not QProcess.startDetached(sys.executable, sys.argv):
            logger.error("No se pudo relanzar %s %s", sys.executable, sys.argv)
            self.toasts.show_message(self.tr("Could not restart: open PianoLab again by hand."), "error")
            return
        QApplication.instance().quit()

    def set_fullscreen(self, is_fullscreen: bool) -> None:
        if self.stack.currentWidget() is not self.work_view:
            return
        self.header.setVisible(not is_fullscreen)
        if is_fullscreen:
            self.jobs_dock.hide()
            self.showFullScreen()
        else:
            self.showNormal()
        self.work_view.set_fullscreen(is_fullscreen)
        self.sync_checked_actions()

    def show_library(self) -> None:
        if self.work_view.is_fullscreen:
            self.set_fullscreen(False)
        self.work_view.close_work()
        self.library_view.refresh()
        self.stack.setCurrentWidget(self.library_view)
        self.header.set_work_mode(False)
        self.setWindowTitle("PianoLab")
        self._update_action_state()
        self.library_view.setFocus()

    def open_work(self, root: Path) -> None:
        try:
            self.work_view.open_work(Path(root))
        except (OSError, ValueError) as error:
            logger.error("No se pudo abrir la obra %s: %s", root, error)
            QMessageBox.warning(self, self.tr("Open work"), self.tr("Could not open the work:\n{error}").format(error=error))
            return
        self.stack.setCurrentWidget(self.work_view)
        self._update_action_state()
        self.sync_checked_actions()

    def reopen_last_work(self) -> None:
        last = self.settings.last_work
        if self.settings.take_reopen_request() and last is not None and last.is_dir():
            self.open_work(last)

    def start_new_from_url(self) -> None:
        self._ask_new_work(is_url=True)

    def start_open_local(self) -> None:
        video, _filter = QFileDialog.getOpenFileName(
            self, self.tr("Open local video"), str(Path.home()),
            self.tr("Video (*.mp4 *.mkv *.webm *.mov *.avi);;All files (*)"),
        )
        if video:
            self._ask_new_work(is_url=False, source=video)

    def _ask_new_work(self, is_url: bool, source: str = "") -> None:
        dialog = NewWorkDialog(source, is_url, self)
        if dialog.exec() != NewWorkDialog.DialogCode.Accepted:
            return
        request = dialog.request()
        title = self.tr("New work")
        if not request.source:
            QMessageBox.warning(self, title, self.tr("The URL or the file is missing."))
            return
        try:
            target = self._target_folder(request)
        except library.LibraryError as error:
            QMessageBox.warning(self, title, self.tr("Could not prepare the folder for the new work.\n\nDetails: {detail}")
                                .format(detail=error))
            return
        arguments = ["fetch", request.source, str(target)]
        if request.name:
            arguments += ["--title", request.name]
        label = self.tr("Download video: {name}").format(name=request.name or request.source)
        job = self.queue.enqueue(label, arguments, target)
        self.fetch_requests[job.id] = request
        self.fetch_targets[job.id] = target
        self.jobs_dock.show()

    @staticmethod
    def _target_folder(request: NewWorkRequest) -> Path:
        if request.is_quick or not request.name:
            return library.quick_dir_for()
        return library.project_dir_for(request.name)

    def _on_job_finished(self, job) -> None:
        if job.status == JobStatus.FAILED:
            self.toasts.show_message(self.tr("Job failed: {label}").format(label=job.label), "error")
        elif job.status == JobStatus.DONE:
            self.toasts.show_message(self.tr("Job finished: {label}").format(label=job.label), "success")
        request = self.fetch_requests.pop(job.id, None)
        target = self.fetch_targets.pop(job.id, None)
        if request is None or target is None or job.status != JobStatus.DONE:
            return
        if not request.is_quick and not request.name:
            target = self._promote_to_project(target)
        self.library_view.refresh()
        self._offer_pipeline(target)

    def _promote_to_project(self, quick_target: Path) -> Path:
        """Sin nombre explícito, el proyecto lleva el título del video."""
        entry = library.read_work_entry(quick_target, is_quick=True)
        if entry is None:
            return quick_target
        try:
            return library.convert_quick_to_project(quick_target, entry.title)
        except (library.LibraryError, OSError) as error:
            logger.error("No se pudo crear el proyecto desde %s: %s", quick_target, error)
            QMessageBox.warning(self, self.tr("Create project"), self.tr(
                "Could not create the project: the work stays as a quick work in {path}.\n\nDetails: {error}").format(
                error=error, path=quick_target))
            return quick_target

    def _offer_pipeline(self, target: Path) -> None:
        entry = library.read_work_entry(target, is_quick=target.parent == library.QUICK_ROOT)
        title = entry.title if entry else target.name
        dialog = PipelineDialog(title, self)
        if dialog.exec() == PipelineDialog.DialogCode.Accepted:
            for step in pipeline_steps(dialog.includes_video()):
                self.queue.enqueue(pipeline_label(step), [step, str(target)], target)
        self.open_work(target)

    def closeEvent(self, event) -> None:
        if self.queue.has_active_jobs():
            answer = QMessageBox.question(
                self, self.tr("Quit"), self.tr("There are jobs in progress. Quitting cancels them. Quit anyway?")
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.queue.cancel_all()
        self.library_view.thumbnails.stop()
        self.work_view.shutdown()
        wait_for_background_work()
        shutdown_process_pool()
        super().closeEvent(event)


def run() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    application = QApplication(sys.argv)
    application.setOrganizationName("piano-lab")
    application.setApplicationName("piano-lab")
    application.setApplicationDisplayName("PianoLab")
    application.setDesktopFileName("piano-lab")
    settings = AppSettings()
    install_language(settings.language)
    theme.apply_dark_theme(application)
    start_process_pool()
    window = MainWindow(settings)
    window.show()
    window.reopen_last_work()
    return application.exec()
