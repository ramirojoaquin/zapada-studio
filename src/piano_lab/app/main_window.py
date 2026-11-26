"""Ventana principal: biblioteca, vista de obra y trabajos, con todos los atajos de shortcuts.py."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QDockWidget, QFileDialog, QMainWindow, QMessageBox, QStackedWidget,
)
from PySide6.QtCore import Qt

from piano_lab import library
from piano_lab.app import theme
from piano_lab.app.help_dialog import HelpDialog
from piano_lab.app.jobs import RUN_SCRIPT, JobQueue, JobStatus, pipeline_steps, PIPELINE_LABELS
from piano_lab.app.jobs_panel import JobsPanel
from piano_lab.app.library_view import LibraryView, NewWorkDialog, NewWorkRequest, PipelineDialog
from piano_lab.app.shortcuts import SHORTCUTS
from piano_lab.app.work_view import WorkView

GLOBAL_ACTIONS = {"toggle_jobs", "show_help", "quit", "reload_sources", "show_library"}

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("piano-lab")
        self.resize(1500, 900)
        self.queue = JobQueue(self)
        self.library_view = LibraryView()
        self.work_view = WorkView(self.queue)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.library_view)
        self.stack.addWidget(self.work_view)
        self.setCentralWidget(self.stack)
        self.jobs_dock = QDockWidget("Trabajos", self)
        self.jobs_dock.setWidget(JobsPanel(self.queue))
        self.jobs_dock.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.jobs_dock)
        self.jobs_dock.hide()
        self.fetch_requests: dict[int, NewWorkRequest] = {}
        self.fetch_targets: dict[int, Path] = {}
        self._build_actions()
        self._connect_signals()
        self.show_library()

    def _build_actions(self) -> None:
        callbacks = {
            **self.work_view.callbacks(),
            "toggle_jobs": self.toggle_jobs,
            "show_library": self.show_library,
            "show_help": lambda: HelpDialog(self).exec(),
            "quit": self.close,
        }
        self.actions_by_id: dict[str, QAction] = {}
        menus: dict[str, object] = {}
        file_menu = self.menuBar().addMenu("Archivo")
        for text, keys, callback in (
            ("Nueva obra desde URL...", "Ctrl+N", self.start_new_from_url),
            ("Abrir video local...", "Ctrl+O", self.start_open_local),
        ):
            action = file_menu.addAction(text, callback)
            action.setShortcut(QKeySequence(keys))
        for spec in SHORTCUTS:
            menu = menus.get(spec.menu) or menus.setdefault(spec.menu, self.menuBar().addMenu(spec.menu))
            action = QAction(spec.label, self)
            action.setShortcuts([QKeySequence(keys) for keys in spec.keys])
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            action.triggered.connect(self._guard(spec.action_id, callbacks[spec.action_id]))
            menu.addAction(action)
            self.addAction(action)
            self.actions_by_id[spec.action_id] = action

    def _guard(self, action_id: str, callback):
        def run_action() -> None:
            if action_id == "reload_sources" and self.stack.currentWidget() is self.library_view:
                self.library_view.refresh()
                return
            callback()

        return run_action

    def _connect_signals(self) -> None:
        self.library_view.open_requested.connect(self.open_work)
        self.library_view.new_from_url_requested.connect(self.start_new_from_url)
        self.library_view.open_local_requested.connect(self.start_open_local)
        self.library_view.jobs_requested.connect(self.toggle_jobs)
        self.work_view.library_requested.connect(self.show_library)
        self.work_view.jobs_requested.connect(self.jobs_dock.show)
        self.work_view.message_posted.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.work_view.work_converted.connect(self.open_work)
        self.queue.job_finished.connect(self._on_job_finished)

    def _update_action_state(self) -> None:
        """En la biblioteca solo valen los atajos globales: las flechas y Espacio quedan para la lista."""
        is_work = self.stack.currentWidget() is self.work_view
        for action_id, action in self.actions_by_id.items():
            action.setEnabled(is_work or action_id in GLOBAL_ACTIONS)

    def toggle_jobs(self) -> None:
        self.jobs_dock.setVisible(not self.jobs_dock.isVisible())

    def show_library(self) -> None:
        self.work_view.close_work()
        self.library_view.refresh()
        self.stack.setCurrentWidget(self.library_view)
        self.setWindowTitle("piano-lab")
        self._update_action_state()

    def open_work(self, root: Path) -> None:
        try:
            self.work_view.open_work(Path(root))
        except (OSError, ValueError, FileNotFoundError) as error:
            logger.error("No se pudo abrir la obra %s: %s", root, error)
            QMessageBox.warning(self, "Abrir obra", f"No se pudo abrir la obra:\n{error}")
            return
        self.stack.setCurrentWidget(self.work_view)
        self._update_action_state()
        self.setWindowTitle(f"{self.work_view.title_label.text()} - piano-lab")

    def start_new_from_url(self) -> None:
        self._ask_new_work(is_url=True)

    def start_open_local(self) -> None:
        video, _filter = QFileDialog.getOpenFileName(
            self, "Abrir video local", str(Path.home()), "Video (*.mp4 *.mkv *.webm *.mov *.avi);;Todos (*)"
        )
        if video:
            self._ask_new_work(is_url=False, source=video)

    def _ask_new_work(self, is_url: bool, source: str = "") -> None:
        dialog = NewWorkDialog(source, is_url, self)
        if dialog.exec() != NewWorkDialog.DialogCode.Accepted:
            return
        request = dialog.request()
        if not request.source:
            QMessageBox.warning(self, "Nueva obra", "Falta la URL o el archivo.")
            return
        try:
            target = self._target_folder(request)
        except library.LibraryError as error:
            QMessageBox.warning(self, "Nueva obra", str(error))
            return
        arguments = ["fetch", request.source, str(target)]
        if request.name:
            arguments += ["--title", request.name]
        job = self.queue.enqueue(f"Bajar video: {request.name or request.source}", arguments, target)
        self.fetch_requests[job.id] = request
        self.fetch_targets[job.id] = target
        self.jobs_dock.show()

    @staticmethod
    def _target_folder(request: NewWorkRequest) -> Path:
        if request.is_quick or not request.name:
            return library.quick_dir_for()
        return library.project_dir_for(request.name)

    def _on_job_finished(self, job) -> None:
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
        title = library.read_work_entry(quick_target, is_quick=True)
        if title is None:
            return quick_target
        try:
            return library.convert_quick_to_project(quick_target, title.title)
        except (library.LibraryError, OSError) as error:
            logger.error("No se pudo crear el proyecto desde %s: %s", quick_target, error)
            QMessageBox.warning(self, "Crear proyecto", f"{error}\nLa obra quedó como rápida en {quick_target}.")
            return quick_target

    def _offer_pipeline(self, target: Path) -> None:
        entry = library.read_work_entry(target, is_quick=target.parent == library.QUICK_ROOT)
        title = entry.title if entry else target.name
        dialog = PipelineDialog(title, self)
        if dialog.exec() == PipelineDialog.DialogCode.Accepted:
            for step in pipeline_steps(dialog.includes_video()):
                self.queue.enqueue(PIPELINE_LABELS[step], [step, str(target)], target)
        self.open_work(target)

    def closeEvent(self, event) -> None:
        if self.queue.has_active_jobs():
            answer = QMessageBox.question(
                self, "Salir", "Hay trabajos en curso. Si salís se cancelan. ¿Salir igual?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.queue.cancel_all()
        self.work_view.shutdown()
        super().closeEvent(event)


def run() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    application = QApplication(sys.argv)
    application.setApplicationName("piano-lab")
    application.setDesktopFileName("piano-lab")
    theme.apply_dark_theme(application)
    window = MainWindow()
    window.show()
    return application.exec()
