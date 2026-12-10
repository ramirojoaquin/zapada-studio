"""Ventana principal: encabezado, biblioteca, vista de obra, trabajos y avisos; todas las acciones salen de
shortcuts.py (atajos, botones del encabezado, paleta de comandos y ayuda)."""
from __future__ import annotations

import gc
import logging
import sys
from pathlib import Path

from PySide6.QtCore import QFile, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.dialogs.about_dialog import AboutDialog
from zapada.app.dialogs.command_palette import CommandPalette
from zapada.app.dialogs.help_dialog import HelpDialog
from zapada.app.dialogs.problem_report_dialog import ProblemReportDialog
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.dialogs.tuner_dialog import TunerDialog
from zapada.app.i18n import install_language
from zapada.app.library.file_filters import media_file_filters
from zapada.app.library.import_batch import ImportBatch
from zapada.app.library.import_session import ImportSession, NewWorkRequest
from zapada.app.library.library_folder import ask_library_folder
from zapada.app.library.library_view import (
    EditWorkDialog,
    LibraryView,
    NewWorkDialog,
    confirm_work_deletion,
    confirm_work_recreation,
)
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID, tooltip_for, translated
from zapada.app.tasks.error_messages import error_text, exception_text
from zapada.app.tasks.job_indicator import JobIndicator
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import LYRICS_STAGE, STRUCTURE_STAGE, PipelineRunner
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.app.tasks.task_session import TaskRequest, TaskSession
from zapada.app.ui import brand, color_palettes, theme
from zapada.app.ui.controls import BadgeButton, ElidedLabel, IconButton, PanelCloseButton, PanelTitleBar
from zapada.app.ui.dialog_runner import run_dialog
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call
from zapada.app.ui.main_thread_gc import install_main_thread_collector
from zapada.app.ui.toasts import ToastHost
from zapada.app.ui.workers import LatestTask, wait_for_background_work
from zapada.app.work.score_actions import ScoreActions, ScoreFormat
from zapada.app.work.take_camera import CameraBackend, FfmpegCameraBackend
from zapada.app.work.work_loader import shutdown_process_pool, start_process_pool
from zapada.app.work.work_view import WorkView
from zapada.audio.audio_input import AudioInput, SoundDeviceBackend
from zapada.errors import CodedError
from zapada.lyrics.document import is_lyrics_edited
from zapada.runtime import legacy_locations, locations, resource_budget
from zapada.structure.document import is_structure_edited
from zapada.works import library, pipeline
from zapada.works.media import UrlKind, classify_url, work_kind
from zapada.works.package import ImportedPackage, import_package
from zapada.works.work import WorkPaths

GLOBAL_ACTIONS = {"toggle_jobs", "show_help", "quit", "reload_sources", "show_library", "new_from_url",
                  "open_local", "import_package", "command_palette", "show_settings", "choose_library_folder", "show_about",
                  "toggle_automatic_parallelism", "toggle_colorblind_palette", "cycle_theme", "report_problem", "search_youtube",
                  "cancel_import_queue", "show_tuner", "calibrate_input_latency",
                  "calibrate_input_latency_by_tapping"}
# VIS-08: Teclado, Notas y Partitura pasaron a Visor y Dividir (siguen en la paleta y con sus atajos).
HEADER_PART_ACTIONS = ("toggle_video", "choose_viewer", "toggle_split", "toggle_sidebar")

logger = logging.getLogger(__name__)

# El ancho máximo de un widget en Qt (QWIDGETSIZE_MAX, que PySide6 no exporta).
QWIDGETSIZE_MAX = (1 << 24) - 1


# El logo del encabezado: deja aire arriba y abajo dentro de theme.HEADER_HEIGHT.
HEADER_LOGO_HEIGHT = 26


class HeaderBar(QFrame):
    """Barra superior: volver, título de la obra con sus chips y Yo toco, partes visibles, pantalla completa, trabajos,
    paleta, ajustes y Acerca de."""

    def __init__(self, actions: dict[str, QAction], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HeaderBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(theme.HEADER_HEIGHT)
        self.back_button = self._action_button(actions["show_library"])
        self.logo_label = brand.WordmarkLabel(HEADER_LOGO_HEIGHT)
        self.title_label = ElidedLabel("")
        self.title_label.setObjectName("HeaderTitle")
        self.title_label.hide()
        self.part_buttons = [self._action_button(actions[action_id]) for action_id in HEADER_PART_ACTIONS]
        self.fullscreen_button = self._action_button(actions["toggle_fullscreen"])
        self.job_indicator = JobIndicator()
        self.jobs_button = BadgeButton("ph.queue", tooltip_for(SHORTCUTS_BY_ID["toggle_jobs"]))
        self.jobs_button.setDefaultAction(actions["toggle_jobs"])
        self.palette_button = self._action_button(actions["command_palette"])
        self.settings_button = self._action_button(actions["show_settings"])
        self.about_button = self._action_button(actions["show_about"])
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, 0, theme.SPACE_2, 0)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.back_button)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(self.logo_label, 1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.title_label, 1)
        self.work_extras: QWidget | None = None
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
        layout.addWidget(self.job_indicator)
        for button in (self.jobs_button, self.palette_button, self.settings_button, self.about_button):
            layout.addWidget(button)

    @staticmethod
    def _action_button(action: QAction) -> QToolButton:
        button = IconButton()
        button.setDefaultAction(action)
        return button

    def set_work_extras(self, extras: QWidget) -> None:
        """Lo que la vista de obra suma junto al título (chips de la obra y Yo toco); se ve solo con una obra abierta."""
        layout = self.layout()
        layout.insertWidget(layout.indexOf(self.title_label) + 1, extras, 1)
        layout.insertSpacing(layout.indexOf(extras), theme.SPACE_3)
        extras.setVisible(self.work_controls.isVisibleTo(self))
        self.work_extras = extras

    def set_work_mode(self, is_work: bool, title: str = "") -> None:
        """En la biblioteca el encabezado muestra el logo; con una obra abierta, el título de la obra."""
        self.back_button.setVisible(is_work)
        self.logo_label.setVisible(not is_work)
        self.title_label.setVisible(is_work)
        self.work_controls.setVisible(is_work)
        if self.work_extras is not None:
            self.work_extras.setVisible(is_work)
        self.title_label.setText(title)
        # Con chips al lado, el título ocupa lo que mide su texto y los chips quedan pegados a él.
        is_fitted = is_work and self.work_extras is not None
        self.title_label.setMaximumWidth(self.title_label.fontMetrics().horizontalAdvance(title) + theme.SPACE_1
                                         if is_fitted else QWIDGETSIZE_MAX)
        self.title_label.update()


def move_path_to_trash(path: Path) -> bool:
    return QFile.moveToTrash(str(path))


class MainWindow(QMainWindow):
    def __init__(self, settings: AppSettings | None = None, audio_input: AudioInput | None = None,
                 camera_backend: CameraBackend | None = None) -> None:
        super().__init__()
        self.settings = settings or AppSettings()
        self.audio_input = audio_input or AudioInput(SoundDeviceBackend(), self.settings.input_device)
        self.tuner_dialog: TunerDialog | None = None
        self.setWindowTitle("Zapada Studio")
        self.resize(1500, 900)
        settings = self.settings
        self.queue = JobQueue(self, device_preference=lambda: settings.transcription_device,
                              parallel_setting=lambda: settings.parallel_setting)
        self.runner = PipelineRunner(self.queue, self.settings, self)
        self.import_batch = ImportBatch(self.queue, self._start_batched_import, self)
        self.library_view = LibraryView()
        self.work_view = WorkView(self.queue, self.settings, self.runner, audio_input=self.audio_input,
                                  camera_backend=camera_backend or FfmpegCameraBackend())
        self.stack = QStackedWidget()
        self.stack.addWidget(self.library_view)
        self.stack.addWidget(self.work_view)
        self.task_sessions: list[TaskSession] = []
        self.task_dialogs: dict[TaskSession, TaskProgressDialog] = {}
        self.has_unseen_failure = False
        self.failed_job: Job | None = None
        self._is_closing = False
        self._is_switching_fullscreen = False
        self._build_actions()
        self.header = HeaderBar(self.actions_by_id)
        self.header.set_work_extras(self.work_view.mix.header_extras)
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        central_layout.addWidget(self.header)
        central_layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.jobs_panel = JobsPanel(self.queue, self.runner)
        self.jobs_panel.set_batch(self.import_batch)
        self.jobs_dock = QDockWidget(self)
        bind_call(self.jobs_dock, lambda: self.jobs_dock.setWindowTitle(self.tr("Jobs")))
        self.jobs_dock.setObjectName("JobsDock")
        self.jobs_dock.setWidget(self.jobs_panel)
        close_jobs = PanelCloseButton(lambda: self.tr("Hide jobs"), "toggle_jobs")
        close_jobs.clicked.connect(self.jobs_dock.hide)
        self.jobs_dock.setTitleBarWidget(PanelTitleBar(lambda: self.tr("Jobs"), close_jobs))
        self.jobs_dock.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea)
        self.jobs_dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.jobs_dock)
        self.jobs_dock.setVisible(self.settings.is_jobs_visible)
        self.toasts = ToastHost(self)
        self._package_import_toast = None
        self.package_import_task = LatestTask("importar un paquete de obra", self)
        self.package_import_task.finished.connect(self._finish_package_import)
        self.package_import_task.failed.connect(self._fail_package_import)
        for widget in (self.stack, self.work_view.stage, self.work_view.multitrack.view, self.work_view.transport):
            self.toasts.follow(widget)
        self.stack.currentChanged.connect(self.toasts.reposition)
        self._connect_signals()
        self.show_library()
        if self.settings.jobs_height:
            QTimer.singleShot(0, self._restore_jobs_height)

    def toast_area(self) -> QRect:
        """Los avisos van en el escenario de la obra abierta; en la biblioteca, abajo a la derecha de ella (nunca sobre
        el panel de trabajos)."""
        if self.stack.currentWidget() is self.work_view:
            return self.work_view.toast_area(self)
        return QRect(self.stack.mapTo(self, QPoint(0, 0)), self.stack.size())

    def _build_actions(self) -> None:
        callbacks = {
            **self.work_view.callbacks(),
            "choose_viewer": self.show_viewer_menu,
            "toggle_jobs": self.toggle_jobs,
            "show_library": self.show_library,
            "new_from_url": self.start_new_from_url,
            "open_local": self.start_open_local,
            "import_package": self.start_import_package,
            "search_youtube": self.start_search_youtube,
            "cancel_import_queue": self.import_batch.cancel_all,
            "command_palette": self.show_palette,
            "show_settings": self.show_settings,
            "show_tuner": self.show_tuner,
            "calibrate_input_latency": lambda: self.show_settings(calibrate=True),
            "calibrate_input_latency_by_tapping": lambda: self.show_settings(tap_calibrate=True),
            "choose_library_folder": self.choose_library_folder,
            "toggle_automatic_parallelism": self.toggle_automatic_parallelism,
            "toggle_colorblind_palette": self.toggle_colorblind_palette,
            "cycle_theme": self.cycle_theme,
            "show_help": self.show_help,
            "show_about": self.show_about,
            "report_problem": self.show_problem_report,
            "quit": self.close,
        }
        self.actions_by_id: dict[str, QAction] = {}
        for spec in SHORTCUTS:
            action = QAction(icon(spec.icon), "", self)
            bind_call(action, lambda action=action, spec=spec: self._retranslate_action(action, spec))
            action.setShortcuts([QKeySequence(keys) for keys in spec.keys])
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            action.setCheckable(spec.is_checkable)
            action.triggered.connect(self._guard(spec.action_id, callbacks[spec.action_id]))
            self.addAction(action)
            self.actions_by_id[spec.action_id] = action

    @staticmethod
    def _retranslate_action(action: QAction, spec) -> None:
        action.setText(translated(spec.label))
        action.setToolTip(tooltip_for(spec))

    def show_viewer_menu(self) -> None:
        """El menú Visor: debajo de su botón del encabezado, o en el escenario si se pidió con el atajo o la paleta
        y el botón no se ve."""
        button = self.header.part_buttons[HEADER_PART_ACTIONS.index("choose_viewer")]
        self.work_view.stage_slots.show_viewer_menu(anchor=button if button.isVisible() else None)

    def _guard(self, action_id: str, callback):
        def run_action() -> None:
            if action_id == "reload_sources" and self.stack.currentWidget() is self.library_view:
                self.library_view.refresh()
                return
            if action_id == "exit_fullscreen" and not self.work_view.is_fullscreen \
                    and not self.work_view.hand_editor.has_selection() and not self.work_view.is_part_open():
                return
            callback()
            self.sync_checked_actions()

        return run_action

    def _connect_signals(self) -> None:
        self.library_view.open_requested.connect(self.open_work)
        self.library_view.new_from_url_requested.connect(self.start_new_from_url)
        self.library_view.open_local_requested.connect(self.start_open_local)
        self.library_view.import_package_requested.connect(self.start_import_package)
        self.library_view.url_dropped.connect(lambda url: self._ask_new_work(is_url=True, source=url))
        self.library_view.file_dropped.connect(lambda path: self._ask_new_work(is_url=False, source=path))
        self.library_view.pipeline_requested.connect(self.show_pipeline_status)
        self.library_view.import_requested.connect(self.show_task_progress)
        self.library_view.delete_requested.connect(self.delete_work)
        self.library_view.edit_requested.connect(self.edit_work)
        self.library_view.recreate_requested.connect(self.recreate_work)
        self.library_view.export_score_requested.connect(self.export_score)
        self.work_view.library_requested.connect(self.show_library)
        self.work_view.task_requested.connect(self.start_task)
        self.score_actions = ScoreActions(self.runner, self.settings, self)
        self.score_actions.task_requested.connect(self.start_task)
        self.score_actions.message_posted.connect(self.toasts.show_message)
        self.header.job_indicator.open_requested.connect(self._open_jobs_from_indicator)
        self.header.job_indicator.dismissed.connect(self._dismiss_failed_job)
        self.jobs_panel.task_requested.connect(self.start_task)
        self.jobs_panel.import_requested.connect(lambda job: self.show_task_progress(job.work_root))
        self.jobs_dock.visibilityChanged.connect(self._on_jobs_visibility)
        self.work_view.message_posted.connect(self.toasts.show_message)
        self.library_view.message_posted.connect(self.toasts.show_message)
        self.work_view.work_converted.connect(self.open_work)
        self.work_view.title_changed.connect(self._on_title_changed)
        self.work_view.fullscreen_requested.connect(self.set_fullscreen)
        self.work_view.tuner_requested.connect(self.show_tuner)
        self.work_view.settings_requested.connect(self.show_settings)
        self.work_view.state_changed.connect(self.sync_checked_actions)
        self.work_view.stages_changed.connect(self.jobs_panel.pipeline_view.refresh)
        self.queue.job_finished.connect(self._on_job_finished)
        self.queue.job_milestone.connect(self._on_job_milestone)
        self.queue.job_added.connect(lambda _job: self._update_activity())
        self.queue.job_changed.connect(lambda _job: self._update_activity())
        self.queue.jobs_removed.connect(lambda _jobs: self._update_activity())

    def toggle_automatic_parallelism(self) -> None:
        """Paleta: alterna entre trabajos en paralelo automáticos y manuales (los cupos manuales se editan en Settings)."""
        is_automatic = self.settings.parallel_mode == resource_budget.AUTOMATIC
        self.settings.parallel_mode = resource_budget.MANUAL if is_automatic else resource_budget.AUTOMATIC
        self.queue.reschedule()
        message = self.tr("Parallel jobs: manual.") if is_automatic else self.tr("Parallel jobs: automatic.")
        self.toasts.show_message(message, "success")

    def toggle_colorblind_palette(self) -> None:
        """Paleta: alterna los colores de datos entre Estándar y Daltonismo (Okabe-Ito), en vivo y recordado."""
        is_colorblind = self.settings.color_palette == color_palettes.COLORBLIND
        palette = color_palettes.STANDARD if is_colorblind else color_palettes.COLORBLIND
        self.settings.color_palette = palette
        theme.apply_palette(palette)
        message = self.tr("Colors: standard.") if is_colorblind else self.tr("Colors: colorblind palette.")
        self.toasts.show_message(message, "success")

    def cycle_theme(self) -> None:
        """Paleta de comandos: pasa al tema siguiente (según el sistema, oscuro, claro), en vivo y recordado."""
        choices = theme.THEME_CHOICES
        choice = choices[(choices.index(theme.theme_choice()) + 1) % len(choices)]
        self.settings.theme = choice
        theme.apply_theme(choice)
        messages = {theme.SYSTEM: self.tr("Theme: follow the system."), theme.DARK: self.tr("Theme: dark."),
                    theme.LIGHT: self.tr("Theme: light.")}
        self.toasts.show_message(messages[choice], "success")

    def _own_checked_state(self, action_id: str) -> bool | None:
        if action_id == "toggle_automatic_parallelism":
            return self.settings.parallel_mode == resource_budget.AUTOMATIC
        if action_id == "toggle_colorblind_palette":
            return self.settings.color_palette == color_palettes.COLORBLIND
        return None

    def sync_checked_actions(self) -> None:
        states = self.work_view.checked_states()
        for action_id, action in self.actions_by_id.items():
            state = self._own_checked_state(action_id)
            if state is None:
                state = self.work_view.checked_state(action_id, states)
            if state is not None and action.isCheckable():
                action.blockSignals(True)
                action.setChecked(state)
                action.blockSignals(False)

    def _update_activity(self) -> None:
        """Contador, punto de falla y anillo del botón de trabajos, y el avance en las tarjetas de la biblioteca."""
        active = [job for job in self.queue.jobs if job.is_active]
        failure_dot = theme.DANGER if self.has_unseen_failure and not active else None
        self.header.jobs_button.set_count(len(active), failure_dot)
        running = next((job for job in active if job.status == JobStatus.RUNNING), None)
        self.header.jobs_button.set_progress(self._job_fraction(running) if running is not None else None)
        self._update_job_indicator(active, running)
        activity: dict[Path, float | None] = {}
        importing: dict[Path, str] = {}
        known = {entry.root for entry in self.library_view.entries}
        for job in active:
            if job.work_root is None or (job.work_root in activity and job.status != JobStatus.RUNNING):
                continue
            activity[job.work_root] = self._job_fraction(job) if job.status == JobStatus.RUNNING else 0.0
            if job.stage == "fetch" and job.work_root not in known:
                importing[job.work_root] = job.work_title or job.label
        self.library_view.set_activity(activity, importing)

    def _update_job_indicator(self, active: list[Job], running: Job | None) -> None:
        """El indicador de la barra superior: lo que corre (o espera) con su avance; sin nada activo, la falla que nadie
        vio todavía; si no, nada."""
        indicator = self.header.job_indicator
        if active:
            shown = running if running is not None else active[0]
            fraction = self._job_fraction(shown) if shown.status == JobStatus.RUNNING else None
            indicator.show_active(shown, fraction, len(active) - 1)
        elif self.failed_job is not None and self.failed_job in self.queue.jobs:
            indicator.show_failure(self.failed_job)
        else:
            indicator.clear()

    def _open_jobs_from_indicator(self) -> None:
        job = self.failed_job
        self.failed_job = None
        self.show_jobs(job)
        self._update_activity()

    def _dismiss_failed_job(self) -> None:
        self.failed_job = None
        self._update_activity()

    def _job_fraction(self, job: Job) -> float | None:
        """El avance de un grupo si el trabajo es parte de uno; si no, el del trabajo."""
        group = self.queue.group_of(job)
        return group.overall_fraction() if group is not None else job.overall_fraction()

    def _update_action_state(self) -> None:
        """En la biblioteca solo valen los atajos globales: las flechas y Espacio quedan para la grilla."""
        is_work = self.stack.currentWidget() is self.work_view
        for action_id, action in self.actions_by_id.items():
            action.setEnabled(is_work or action_id in GLOBAL_ACTIONS)

    def _on_title_changed(self, title: str) -> None:
        self.header.set_work_mode(True, title)
        self.setWindowTitle(f"{title} - Zapada Studio")

    def toggle_jobs(self) -> None:
        self.jobs_dock.setVisible(not self.jobs_dock.isVisible())

    def show_jobs(self, job: Job | None = None, open_log: bool = False) -> None:
        self.jobs_dock.show()
        self.jobs_panel.reveal_job(job, open_log)

    def show_pipeline_status(self, root: Path) -> None:
        entry = next((entry for entry in self.library_view.entries if entry.root == root), None)
        self.jobs_panel.set_work(Path(root), entry.title if entry else "")
        self.jobs_dock.show()

    def _on_jobs_visibility(self, is_visible: bool) -> None:
        """Guarda si el panel queda abierto, salvo cuando lo esconde la pantalla completa o el cierre."""
        action = self.actions_by_id["toggle_jobs"]
        action.blockSignals(True)
        action.setChecked(is_visible)
        action.blockSignals(False)
        if is_visible:
            self.has_unseen_failure = False
            self.failed_job = None
            self._update_activity()
        if self._is_closing or self._is_switching_fullscreen or self.work_view.is_fullscreen or not self.isVisible():
            return
        self.settings.is_jobs_visible = is_visible
        if not is_visible and self.jobs_dock.height() > 0:
            self.settings.jobs_height = self.jobs_dock.height()

    def _restore_jobs_height(self) -> None:
        self.resizeDocks([self.jobs_dock], [self.settings.jobs_height], Qt.Orientation.Vertical)

    def show_palette(self) -> None:
        """La paleta con las acciones fijas y, con una obra abierta, las que dependen de ella (la curación de Otros).
        Se borra al cerrarse: sus acciones propias viven con ella."""
        is_work_shown = self.stack.currentWidget() is self.work_view
        commands = (self.work_view.mix.palette_commands() + self.work_view.lyrics_palette_commands()
                    + self.work_view.score_sync_palette_commands()
                    + self.work_view.harmony_palette_commands()
                    if is_work_shown else [])
        palette = CommandPalette(self.actions_by_id, self, commands)
        palette.place_over(self)
        chosen_action = palette.chosen if run_dialog(palette) else None
        if chosen_action is not None:
            chosen_action.trigger()

    def show_help(self) -> None:
        dialog = HelpDialog(self)
        dialog.about_requested.connect(self.show_about)
        dialog.report_requested.connect(self.show_problem_report)
        run_dialog(dialog)

    def choose_library_folder(self) -> None:
        """Paleta: elige la carpeta de la biblioteca (proyectos y obras rápidas) sin abrir Settings."""
        if locations.is_library_fixed_by_variable():
            self.toasts.show_message(self.tr("The library folder is set by the ZAPADA_LIBRARY_DIR variable."), "error")
            return
        folder = ask_library_folder(self)
        if folder is None:
            return
        locations.set_library_dir(None if folder == locations.default_library_dir() else folder)
        self.library_view.refresh()
        self.toasts.show_message(self.tr("Library folder: {folder}").format(folder=folder), "success")

    def show_about(self) -> None:
        run_dialog(AboutDialog(self))

    def show_problem_report(self) -> None:
        run_dialog(ProblemReportDialog(self))

    def show_tuner(self) -> None:
        if self.tuner_dialog is None:
            self.tuner_dialog = TunerDialog(self.settings, self.audio_input, self)
        self.tuner_dialog.show()
        self.tuner_dialog.raise_()
        self.tuner_dialog.activateWindow()

    def show_settings(self, calibrate: bool = False, tap_calibrate: bool = False) -> None:
        dialog = SettingsDialog(self.settings, self, self.audio_input, self.work_view.midi)
        if calibrate:
            QTimer.singleShot(0, dialog.calibrate_latency)
        if tap_calibrate:
            QTimer.singleShot(0, dialog.calibrate_latency_by_tapping)
        if not run_dialog(dialog):
            return
        has_language_changed = dialog.save()
        if dialog.has_library_changed:
            self.library_view.refresh()
        self.queue.reschedule()
        self.sync_checked_actions()
        if has_language_changed:
            install_language(self.settings.language)
        self.work_view.set_keyboard_placement(self.settings.fullscreen_keyboard)
        self.work_view.midi.configure(self.settings.midi_input, self.settings.midi_output)
        self.work_view.wait_session.set_guide_channel(self.settings.midi_guide_channel)
        try:
            self.audio_input.select_device(self.settings.input_device)
        except CodedError as error:
            self.toasts.show_message(error_text(error.info), "error")
        self.toasts.show_message(self.tr("Settings saved."), "success")

    def set_fullscreen(self, is_fullscreen: bool) -> None:
        if self.stack.currentWidget() is not self.work_view:
            return
        self.header.setVisible(not is_fullscreen)
        self._is_switching_fullscreen = True
        if is_fullscreen:
            self.jobs_dock.hide()
            self.showFullScreen()
        else:
            self.showNormal()
            self.jobs_dock.setVisible(self.settings.is_jobs_visible)
        self._is_switching_fullscreen = False
        self.work_view.set_fullscreen(is_fullscreen)
        self.sync_checked_actions()

    def show_library(self) -> None:
        if self.work_view.is_fullscreen:
            self.set_fullscreen(False)
        self.work_view.close_work()
        self.queue.set_priority_root(None)
        self.library_view.refresh()
        self.stack.setCurrentWidget(self.library_view)
        self.header.set_work_mode(False)
        self.setWindowTitle("Zapada Studio")
        self._update_action_state()
        self.library_view.setFocus()

    def open_work(self, root: Path) -> None:
        try:
            self.work_view.open_work(Path(root))
        except (OSError, ValueError, CodedError) as error:
            logger.error("No se pudo abrir la obra %s: %s", root, error)
            QMessageBox.warning(self, self.tr("Open work"), self.tr("Could not open the work:\n{error}").format(
                error=exception_text(error)))
            return
        self.stack.setCurrentWidget(self.work_view)
        self.queue.set_priority_root(self.work_view.paths.root)
        self.jobs_panel.set_work(self.work_view.paths.root, str(self.work_view.work_document.get("title") or ""))
        self._update_action_state()
        self.sync_checked_actions()

    def delete_work(self, root: Path) -> None:
        """Manda una obra a la papelera del sistema: se niega si tiene trabajos en marcha, la cierra si está abierta
        y limpia lo que se recordaba de ella."""
        root = Path(root)
        entry = next((entry for entry in self.library_view.entries if entry.root == root), None)
        title = entry.title if entry else root.name
        if self.queue.has_active_jobs(root):
            QMessageBox.information(self, self.tr("Delete work"), self.tr(
                "\"{title}\" has jobs in progress. Wait for them to finish or cancel them first.").format(title=title))
            return
        if not confirm_work_deletion(title, self):
            return
        is_open = self.work_view.paths is not None and self.work_view.paths.root == root.resolve()
        if is_open:
            self.show_library()
        try:
            library.trash_work(root, move_path_to_trash)
        except (library.LibraryError, OSError) as error:
            logger.error("No se pudo mandar la obra %s a la papelera: %s", root, error)
            self.toasts.show_message(lambda failure=error: self.tr("Could not move \"{title}\" to the trash: {error}").format(
                title=title, error=exception_text(failure)), "error")
            return
        self.settings.forget_work(root)
        self.library_view.refresh()
        self.toasts.show_message(self.tr("\"{title}\" moved to the trash.").format(title=title), "info")

    def _entry_for(self, root: Path) -> library.WorkEntry | None:
        return next((entry for entry in self.library_view.entries if entry.root == root), None)

    def edit_work(self, root: Path) -> None:
        """Cambia el título y el artista de la obra (en obra.json)."""
        root = Path(root)
        entry = self._entry_for(root)
        if entry is None or self.queue.has_active_jobs(root):
            return
        dialog = EditWorkDialog(entry.title, entry.artist, self)
        if not run_dialog(dialog):
            return
        try:
            if dialog.title() != entry.title or dialog.artist() != entry.artist:
                library.rename_work(root, dialog.title(), dialog.artist())
        except library.LibraryError as error:
            logger.error("No se pudo cambiar el título de %s: %s", root, error)
            self.toasts.show_message(lambda failure=error: self.tr("Could not save the changes: {error}").format(
                error=exception_text(failure)), "error")
            return
        self.library_view.refresh()

    def recreate_work(self, root: Path) -> None:
        """Vuelve a importar la obra desde su fuente original (enlace o archivo local) y corre todo el pipeline; lo
        que existía se copia antes a Transcripcion/backups. Sin la fuente no hace nada y explica por qué."""
        root = Path(root)
        entry = self._entry_for(root)
        title = entry.title if entry else root.name
        title_box = self.tr("Recreate work")
        if self.queue.has_active_jobs(root):
            QMessageBox.information(self, title_box, self.tr(
                "\"{title}\" has jobs in progress. Wait for them to finish or cancel them first.").format(title=title))
            return
        paths = WorkPaths(root)
        document = pipeline.read_work_document(paths)
        local_file = pipeline.local_source(document)
        source = str(local_file) if local_file is not None else str(document.get("source_url") or "")
        if not source or (local_file is not None and not local_file.is_file()):
            QMessageBox.warning(self, title_box, self.tr(
                "The original source of \"{title}\" is not available ({source}), so it cannot be recreated. "
                "Nothing was changed.").format(title=title, source=source or self.tr("no source recorded")))
            return
        if not confirm_work_recreation(title, self):
            return
        if self.work_view.paths is not None and self.work_view.paths.root == root.resolve():
            self.show_library()
        fetch = self.runner.request(root, "fetch", document)
        job = self.queue.enqueue(self.tr("Recreate: {name}").format(name=title), fetch.arguments, root, "fetch",
                                 fetch.before_start, title)
        request = NewWorkRequest(source, title, library.is_quick_work(root), kind=work_kind(document),
                                 is_video_wanted=pipeline.is_video_wanted(document),
                                 is_lyrics_wanted=pipeline.is_lyrics_wanted(document))
        self._begin_import_session(request, title, root, job)

    def export_score(self, root: Path, extension: str) -> None:
        """Exporta la partitura desde la tarjeta de la biblioteca con el mismo recorrido que la barra de la obra."""
        entry = self._entry_for(Path(root))
        self.score_actions.export(Path(root), entry.title if entry else Path(root).name, ScoreFormat(extension))

    def start_new_from_url(self) -> None:
        self._ask_new_work(is_url=True)

    def start_open_local(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, self.tr("Open local file"), str(Path.home()), media_file_filters())
        if path:
            self._ask_new_work(is_url=False, source=path)

    def start_import_package(self) -> None:
        """Importar un paquete `.zapada` (COMP-30): crea la obra en la biblioteca y, si vino sin audio, baja el audio
        desde el enlace guardado con el paso fetch de siempre."""
        path, _filter = QFileDialog.getOpenFileName(self, self.tr("Import work package"), str(Path.home()),
                                                    self.tr("Zapada work package (*.zapada)"))
        if path:
            self.import_package_file(Path(path))

    def import_package_file(self, source: Path) -> None:
        """Descomprime el paquete en un hilo de fondo (puede traer audio y pistas separadas): la ventana sigue viva y un
        aviso fijo dice que se está importando hasta que termina."""
        if self.package_import_task.is_running:
            self.toasts.show_message(self.tr("A package is already being imported. Wait for it to finish."), "info")
            return
        self._package_import_toast = self.toasts.show_message(
            self.tr("Importing the package \"{name}\"...").format(name=source.stem), "info")
        self._package_import_toast.keep_open()
        self.package_import_task.start(self._read_package, source)

    @staticmethod
    def _read_package(source: Path) -> ImportedPackage | CodedError:
        """En el hilo de fondo: el error con código viaja como resultado para conservar su código y sus datos."""
        try:
            return import_package(source)
        except CodedError as error:
            logger.error("No se pudo importar el paquete %s: %s", source, error)
            return error

    def _finish_package_import(self, outcome: ImportedPackage | CodedError) -> None:
        self._close_package_import_toast()
        if isinstance(outcome, CodedError):
            QMessageBox.warning(self, self.tr("Import work package"), error_text(outcome.info))
            return
        self.library_view.refresh()
        self.toasts.show_message(self.tr("Work \"{title}\" imported from the package.").format(
            title=outcome.manifest.title or outcome.root.name), "info")
        if outcome.needs_audio_download:
            self.start_task(self.runner.stage_task(outcome.root, "fetch", outcome.manifest.title or outcome.root.name))

    def _fail_package_import(self, message: str) -> None:
        self._close_package_import_toast()
        QMessageBox.warning(self, self.tr("Import work package"), message)

    def _close_package_import_toast(self) -> None:
        toast, self._package_import_toast = self._package_import_toast, None
        if toast is not None:
            toast.dismiss()

    def start_search_youtube(self) -> None:
        """Paleta: el cuadro de obra nueva con el cursor en el buscador de YouTube."""
        self._ask_new_work(is_url=True, focus_search=True)

    def _ask_new_work(self, is_url: bool, source: str = "", focus_search: bool = False) -> None:
        dialog = NewWorkDialog(source, is_url, self)
        if focus_search and dialog.search_panel is not None:
            dialog.search_panel.search_edit.setFocus()
        if not run_dialog(dialog):
            return
        requests = dialog.requests()
        title = self.tr("New work")
        if not requests[0].source:
            QMessageBox.warning(self, title, self.tr("The URL or the file is missing."))
            return
        if any(classify_url(request.source) == UrlKind.SPOTIFY_COLLECTION for request in requests):
            QMessageBox.warning(self, title, self.tr(
                "Only single Spotify tracks can be imported, not albums, playlists or artists. "
                "Paste the link of one track."))
            return
        if len(requests) == 1 and not self.import_batch.is_busy:
            self.start_import(requests[0])
        else:
            self.import_batch.add(requests)

    def _start_batched_import(self, request: NewWorkRequest) -> ImportSession | None:
        """Arranca la obra que le toca a la cola de importación: su diálogo de progreso solo se abre si hay que decidir
        el modo."""
        return self.start_import(request, is_dialog_shown=False)

    def start_import(self, request: NewWorkRequest, is_dialog_shown: bool = True) -> ImportSession | None:
        """Encola el fetch de una obra nueva y abre el diálogo de progreso (salvo en una cola de varias obras, donde
        solo se abre si hay que decidir el modo); el pipeline sigue solo al terminar."""
        try:
            target = self._target_folder(request)
        except library.LibraryError as error:
            QMessageBox.warning(self, self.tr("New work"), self.tr(
                "Could not prepare the folder for the new work.\n\nDetails: {detail}").format(
                detail=exception_text(error)))
            return None
        arguments = ["fetch", request.source, str(target)]
        if request.name:
            arguments += ["--title", request.name]
        if not request.is_video_wanted:
            arguments.append("--audio-only")
        if not request.is_lyrics_wanted:
            arguments.append("--no-lyrics")
        title = request.name or request.source
        label = self.tr("Import: {name}").format(name=title)
        job = self.queue.enqueue(label, arguments, target, "fetch", work_title=title)
        return self._begin_import_session(request, title, target, job, is_dialog_shown)

    def _begin_import_session(self, request: NewWorkRequest, title: str, target: Path, job: Job,
                              is_dialog_shown: bool = True) -> ImportSession:
        """Arma la sesión de una importación (nueva o una obra recreada) y abre su diálogo de progreso."""
        session = ImportSession(self.queue, self.runner, request, title, target, job, self)
        session.is_promotion_pending = not request.is_quick and not request.name
        session.on_finish = lambda: self.open_work(session.root)
        self._show_task_dialog(session, is_dialog_shown)
        return session

    def start_task(self, request: TaskRequest) -> TaskSession | None:
        """Encola lo que pide una acción (generar la partitura, rehacer un paso...) y abre su diálogo de progreso,
        el mismo que el de una importación. Si no hay nada que encolar no abre nada; si falla, lo dice."""
        if not self._confirm_lyrics_replacement(request) or not self._confirm_structure_replacement(request):
            return None
        self._forget_finished_tasks(request.root)
        try:
            jobs = request.enqueue()
        except (OSError, ValueError, CodedError) as error:
            logger.error("No se pudo encolar \"%s\": %s", request.title, error)
            self.toasts.show_message(lambda failure=error: exception_text(failure), "error")
            return None
        if not jobs:
            return None
        session = TaskSession.from_request(self.queue, self.runner, request, jobs, self)
        self._show_task_dialog(session)
        return session

    def _confirm_lyrics_replacement(self, request: TaskRequest) -> bool:
        """Único paso por el que pasan las acciones que rehacen la letra (el botón Rehacer del panel de trabajos, el
        panel Obra, la paleta, "Hacer todo"): si la letra se corrigió a mano y la acción la va a pisar, pregunta."""
        if LYRICS_STAGE not in request.stages or not is_lyrics_edited(WorkPaths(request.root).lyrics_file):
            return True
        return self.ask_lyrics_replacement()

    def _confirm_structure_replacement(self, request: TaskRequest) -> bool:
        """Lo mismo para las secciones: si se corrigieron a mano (renombradas o con un límite movido) y la acción las
        va a rehacer, pregunta."""
        if STRUCTURE_STAGE not in request.stages or not is_structure_edited(WorkPaths(request.root).structure_file):
            return True
        return QMessageBox.question(
            self, self.tr("Replace the corrected sections?"),
            self.tr("You corrected the song sections by hand. Finding them again replaces them and the corrections "
                    "are lost (a copy stays in the backups folder of the work). Continue?")
        ) == QMessageBox.StandardButton.Yes

    def ask_lyrics_replacement(self) -> bool:
        return QMessageBox.question(
            self, self.tr("Replace the corrected lyrics?"),
            self.tr("You corrected these lyrics by hand. Doing the lyrics again replaces them and the corrections are "
                    "lost (a copy stays in the backups folder of the work). Continue?")
        ) == QMessageBox.StandardButton.Yes

    def _show_task_dialog(self, session: TaskSession, is_shown: bool = True) -> None:
        dialog = TaskProgressDialog(session, self)
        self.task_sessions.append(session)
        self.task_dialogs[session] = dialog
        if is_shown:
            dialog.show()

    def _forget_finished_tasks(self, root: Path) -> None:
        """Las acciones ya terminadas de la obra y cuyo diálogo está cerrado no se guardan: solo la importación
        se reabre desde la tarjeta."""
        for session in [session for session in self.task_sessions if not isinstance(session, ImportSession)
                        and session.root == root and not session.is_active
                        and not self.task_dialogs[session].isVisible()]:
            self.task_sessions.remove(session)
            self.task_dialogs.pop(session).deleteLater()
            session.deleteLater()

    def show_task_progress(self, root: Path) -> None:
        """Reabre el diálogo de la acción de esa obra (desde su tarjeta o desde el panel de trabajos)."""
        session = next((session for session in reversed(self.task_sessions) if session.root == root
                        or any(job.work_root == root for job in session.jobs)), None)
        if session is None:
            self.toasts.show_message(self.tr("There is nothing in progress for this work."), "info")
            return
        dialog = self.task_dialogs[session]
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    @staticmethod
    def _target_folder(request: NewWorkRequest) -> Path:
        if request.is_quick or not request.name:
            return library.quick_dir_for()
        return library.project_dir_for(request.name)

    def _on_job_finished(self, job: Job) -> None:
        """Con el panel a la vista el aviso sobra (y taparía las tarjetas): el panel ya muestra cómo terminó."""
        is_panel_visible = self.jobs_dock.isVisible()
        if job.status == JobStatus.FAILED and not is_panel_visible:
            self.has_unseen_failure = True
            self.failed_job = job
            self._update_activity()
            self.toasts.show_message(self.tr("Job failed: {label}").format(label=job.label), "error",
                                     self.tr("Show details"), lambda: self.show_jobs(job))
        elif job.status == JobStatus.DONE and not is_panel_visible:
            self.toasts.show_message(self.tr("Job finished: {label}").format(label=job.label), "success")
        session = next((session for session in self.task_sessions if session.owns(job)), None)
        if session is None:
            return
        if isinstance(session, ImportSession):
            if job is session.fetch_job and job.status == JobStatus.DONE:
                session.start_pipeline()
            else:
                session.continue_after(job)
            self._promote_when_idle(session)
        elif session.finishes_itself and session.is_succeeded and not session.has_finished:
            session.finish()
            self.task_dialogs[session].close()

    def _on_job_milestone(self, job: Job, milestone: str) -> None:
        """El fetch dejó el audio listo: los pasos que solo lo necesitan arrancan mientras el video sigue bajando."""
        session = next((session for session in self.task_sessions
                        if isinstance(session, ImportSession) and session.fetch_job is job), None)
        if session is not None and milestone == pipeline.AUDIO_MILESTONE:
            session.start_early_pipeline()

    def _promote_when_idle(self, session: ImportSession) -> None:
        """Una importación sin nombre pasa a proyecto (con el título del video) cuando ya no hay trabajos suyos
        corriendo ni en cola: mover la carpeta antes dejaría a los pasos en marcha sin su obra."""
        if not session.is_fetch_done or session.has_unfinished_jobs or session.pending_stages \
                or session.has_follow_up:
            return
        if not session.is_promotion_pending:
            return
        session.is_promotion_pending = False
        target = self._promote_to_project(session.root)
        self.library_view.refresh()
        entry = library.read_work_entry(target, is_quick=library.is_quick_work(target))
        session.update_work(target, entry.title if entry else session.title)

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
                error=exception_text(error), path=quick_target))
            return quick_target

    def closeEvent(self, event) -> None:
        if self.queue.has_active_jobs():
            answer = QMessageBox.question(
                self, self.tr("Quit"), self.tr("There are jobs in progress. Quitting cancels them. Quit anyway?")
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.queue.cancel_all()
        if self.jobs_dock.isVisible() and not self.work_view.is_fullscreen:
            self.settings.jobs_height = self.jobs_dock.height()
        self._is_closing = True
        self.library_view.thumbnails.stop()
        self.work_view.shutdown()
        if self.tuner_dialog is not None:
            self.tuner_dialog.close()
        self.audio_input.close()
        wait_for_background_work()
        shutdown_process_pool()
        super().closeEvent(event)


def identify_application(application: QApplication) -> None:
    """Nombre, archivo de escritorio e ícono de la app: la ventana principal y cada diálogo heredan el ícono."""
    application.setOrganizationName("zapada")
    application.setApplicationName("zapada")
    application.setApplicationDisplayName("Zapada Studio")
    application.setDesktopFileName("zapada-studio")
    application.setWindowIcon(brand.app_icon())


def run() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    legacy_locations.migrate_legacy_locations()
    application = QApplication(sys.argv)
    identify_application(application)
    application.aboutToQuit.connect(shutdown_process_pool)
    install_main_thread_collector(application)
    settings = AppSettings()
    install_language(settings.language)
    theme.apply_theme(settings.theme, application)
    theme.apply_palette(settings.color_palette)
    start_process_pool()
    window = MainWindow(settings)
    window.show()
    window.work_view.live_piano.start_loading()
    # Lo que existe al arrancar (módulos, la ventana y sus vistas) vive toda la ejecución: congelado, la recolección
    # completa solo recorre lo creado después.
    gc.collect()
    gc.freeze()
    return application.exec()
