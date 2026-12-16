"""Main window: header, library, work view, jobs and notices; every action comes from shortcuts.py (shortcuts, header
buttons, command palette and help)."""
from __future__ import annotations

import gc
import logging
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import QEvent, QFile, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QGuiApplication, QKeySequence, QWindowStateChangeEvent
from PySide6.QtWidgets import QApplication, QDockWidget, QMainWindow, QMessageBox, QVBoxLayout, QWidget

from zapada.app.dialogs.about_dialog import AboutDialog
from zapada.app.dialogs.command_palette import CommandPalette
from zapada.app.dialogs.engine_setup_dialog import EngineSetupDialog, interface_languages
from zapada.app.dialogs.file_folders import FileKind, ask_open_file
from zapada.app.dialogs.help_dialog import HelpDialog
from zapada.app.dialogs.problem_report_dialog import ProblemReportDialog
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.dialogs.singing_terms import confirm_singing_terms, install_voice_arguments
from zapada.app.dialogs.tuner_dialog import TunerDialog
from zapada.app.header_bar import HEADER_PART_ACTIONS, HeaderBar
from zapada.app.i18n import install_language
from zapada.app.library.library_folder import ask_library_folder
from zapada.app.library.library_view import LibraryView
from zapada.app.library.work_dialogs import (
    EditWorkDialog,
    NewWorkDialog,
    confirm_work_deletion,
    confirm_work_recreation,
)
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID, ShortcutSpec, tooltip_for, translated
from zapada.app.single_instance import InstanceServer
from zapada.app.startup import SplashWindow, StartupPhase, StartupProgress
from zapada.app.tasks.error_messages import error_text, exception_text
from zapada.app.tasks.import_session import NewWorkRequest
from zapada.app.tasks.job_context import build_job_context
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.sound_packs import SoundPackInstaller
from zapada.app.tasks.task_coordinator import TaskCoordinator
from zapada.app.ui import color_palettes, theme
from zapada.app.ui.controls import PanelCloseButton, PanelTitleBar
from zapada.app.ui.current_page_stack import CurrentPageStack
from zapada.app.ui.dialog_runner import run_dialog
from zapada.app.ui.file_filters import media_file_filters
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call
from zapada.app.ui.main_thread_gc import install_main_thread_collector
from zapada.app.ui.toasts import Toast, ToastHost
from zapada.app.ui.workers import LatestTask, wait_for_background_work
from zapada.app.update_controller import UpdateController
from zapada.app.window_placement import DEFAULT_WINDOW_SIZE, centered_in, clamp_to_screen
from zapada.app.work.score_actions import ScoreActions, ScoreFormat
from zapada.app.work.work_loader import shutdown_process_pool, start_process_pool
from zapada.app.work.work_view import WorkView
from zapada.audio.audio_input import AudioInput, SoundDeviceBackend
from zapada.audio.stutter_watch import StutterWatch
from zapada.errors import CodedError
from zapada.runtime import addons, bundle, engine_options, engine_setup, installers, locations, resource_budget
from zapada.runtime.processes import kill_children_with_app
from zapada.separation.grouping import read_grouping_settings
from zapada.works import library, pipeline
from zapada.works.media import UrlKind, classify_url, has_media_suffix, work_kind
from zapada.works.package import ImportedPackage, import_package
from zapada.works.stages import FETCH_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# A step that failed because a program is missing offers to install it with one click.
ADDON_FOR_ERROR = {"musescore-missing": addons.MUSESCORE, "audiveris-missing": addons.AUDIVERIS,
                   "singing-voice-missing": addons.OPENUTAU}
ADDON_NAMES = addons.DISPLAY_NAMES
# Height of the Jobs panel until the user resizes it: without it the work area, which now shrinks to fit a small
# screen, would leave the panel most of the window.
DEFAULT_JOBS_HEIGHT = 250


def move_path_to_trash(path: Path) -> bool:
    return QFile.moveToTrash(str(path))


class MainWindow(QMainWindow):
    def __init__(self, settings: AppSettings | None = None, audio_input: AudioInput | None = None,
                 progress: StartupProgress | None = None) -> None:
        super().__init__()
        enter_phase = progress.enter if progress is not None else (lambda _phase: None)
        enter_phase(StartupPhase.BUILDING_WINDOW)
        self.settings = settings or AppSettings()
        self.settings.publish_grouping()
        self.audio_input = audio_input or AudioInput(SoundDeviceBackend(), self.settings.input_device)
        self.tuner_dialog: TunerDialog | None = None
        self.setWindowTitle("Zapada Studio")
        self.resize(DEFAULT_WINDOW_SIZE)
        settings = self.settings
        self.queue = JobQueue(self, device_preference=lambda: settings.transcription_device,
                              engine_environment=lambda: settings.engine_environment,
                              parallel_setting=lambda: settings.parallel_setting)
        self.runner = PipelineRunner(self.queue, self.settings, self)
        self.library_view = LibraryView(settings)
        enter_phase(StartupPhase.PREPARING_PRACTICE_AREA)
        self.work_view = WorkView(self.queue, self.settings, self.runner, audio_input=self.audio_input)
        self.track_mixer = self.work_view.controller.track_mixer
        self.work_view.controller.set_audio_output(self.settings.audio_output)
        self.stutter_watch = StutterWatch()
        self.stack = CurrentPageStack()
        self.stack.addWidget(self.library_view)
        self.stack.addWidget(self.work_view)
        self.toasts = ToastHost(self)
        self.update_controller = UpdateController(self.toasts, self.settings, self)
        self.update_controller.restart_requested.connect(self.close)
        self.sound_packs = SoundPackInstaller(self.queue, self.toasts, self)
        self.tasks = TaskCoordinator(self, self.queue, self.runner, self.library_view, self.toasts)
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
        self._package_import_toast = None
        self.package_import_task = LatestTask("import a work package", self)
        self.package_import_task.finished.connect(self._finish_package_import)
        self.package_import_task.failed.connect(self._fail_package_import)
        for widget in (self.stack, self.work_view.stage, self.work_view.multitrack.view, self.work_view.transport):
            self.toasts.follow(widget)
        self.stack.currentChanged.connect(self.toasts.reposition)
        self._connect_signals()
        enter_phase(StartupPhase.OPENING_LIBRARY)
        self.show_library()
        QTimer.singleShot(0, self._restore_jobs_height)

    def toast_area(self) -> QRect:
        """Notices go on the stage of the open work; in the library, at the bottom right of it (never over the jobs
        panel). While the window is still being built the stack has no place in it yet: the whole window."""
        if not self.isAncestorOf(self.stack):
            return self.rect()
        if self.stack.currentWidget() is self.work_view:
            return self.work_view.toast_area(self)
        return QRect(self.stack.mapTo(self, QPoint(0, 0)), self.stack.size())

    def _build_actions(self) -> None:
        callbacks = {
            **self.work_view.callbacks(),
            "reload_sources": self.reload_sources,
            "exit_fullscreen": self.escape,
            "choose_viewer": self.show_viewer_menu,
            "toggle_jobs": self.toggle_jobs,
            "show_library": self.show_library,
            "new_from_url": self.start_new_from_url,
            "open_local": self.start_open_local,
            "import_package": self.start_import_package,
            "search_youtube": self.start_search_youtube,
            "command_palette": self.show_palette,
            "show_settings": self.show_settings,
            "show_tuner": self.show_tuner,
            "calibrate_input_latency": lambda: self.show_settings(calibrate=True),
            "calibrate_input_latency_by_tapping": lambda: self.show_settings(tap_calibrate=True),
            "choose_library_folder": self.choose_library_folder,
            "toggle_automatic_parallelism": self.toggle_automatic_parallelism,
            "toggle_colorblind_palette": self.toggle_colorblind_palette,
            "toggle_high_contrast": self.toggle_high_contrast,
            "cycle_theme": self.cycle_theme,
            "show_help": self.show_help,
            "check_for_updates": lambda: self.update_controller.check_now(show_card=True),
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
            action.triggered.connect(self._guard(callbacks[spec.action_id]))
            self.addAction(action)
            self.actions_by_id[spec.action_id] = action

    @staticmethod
    def _retranslate_action(action: QAction, spec: ShortcutSpec) -> None:
        action.setText(translated(spec.label))
        action.setToolTip(tooltip_for(spec))

    def show_viewer_menu(self) -> None:
        """The Viewer menu: below its header button, or on the stage if it was requested with the shortcut or the
        palette and the button is not visible."""
        button = self.header.part_buttons[HEADER_PART_ACTIONS.index("choose_viewer")]
        self.work_view.stage_slots.show_viewer_menu(anchor=button if button.isVisible() else None)

    def _guard(self, callback: Callable[[], None]) -> Callable[[], None]:
        def run_action() -> None:
            callback()
            self.sync_checked_actions()

        return run_action

    def reload_sources(self) -> None:
        """F5: the library grid refreshes; with a work open its note sources reload."""
        if self.stack.currentWidget() is self.library_view:
            self.library_view.refresh()
        else:
            self.work_view.callbacks()["reload_sources"]()

    def escape(self) -> None:
        """Esc does something only with a note selection, an open part or full screen to leave."""
        work_view = self.work_view
        if work_view.is_fullscreen or work_view.hand_editor.has_selection() or work_view.is_part_open():
            work_view.escape()

    def _connect_signals(self) -> None:
        self.library_view.open_requested.connect(self.open_work)
        self.tasks.work_open_requested.connect(self.open_work)
        self.library_view.new_from_url_requested.connect(self.start_new_from_url)
        self.library_view.open_local_requested.connect(self.start_open_local)
        self.library_view.import_package_requested.connect(self.start_import_package)
        self.library_view.url_dropped.connect(lambda url: self._ask_new_work(is_url=True, source=url))
        self.library_view.file_dropped.connect(lambda path: self._ask_new_work(is_url=False, source=path))
        self.library_view.pipeline_requested.connect(self.show_pipeline_status)
        self.library_view.import_requested.connect(self.tasks.show_task_progress)
        self.library_view.delete_requested.connect(self.delete_work)
        self.library_view.edit_requested.connect(self.edit_work)
        self.library_view.recreate_requested.connect(self.recreate_work)
        self.library_view.export_score_requested.connect(self.export_score)
        self.work_view.library_requested.connect(self.show_library)
        self.work_view.task_requested.connect(self.tasks.start_task)
        self.score_actions = ScoreActions(self.runner, self.settings, self)
        self.score_actions.task_requested.connect(self.tasks.start_task)
        self.score_actions.message_posted.connect(self.toasts.show_message)
        self.score_actions.addon_requested.connect(self.offer_addon)
        self.work_view.score_actions.addon_requested.connect(self.offer_addon)
        self.header.job_indicator.open_requested.connect(self._open_jobs_from_indicator)
        self.header.job_indicator.dismissed.connect(self._dismiss_failed_job)
        self.jobs_panel.task_requested.connect(self.tasks.start_task)
        self.jobs_panel.import_requested.connect(lambda job: self.tasks.show_task_progress(job.work_root))
        self.jobs_panel.report_requested.connect(self.show_job_problem_report)
        self.jobs_dock.visibilityChanged.connect(self._on_jobs_visibility)
        self.work_view.message_posted.connect(self.toasts.show_message)
        self.track_mixer.underflowed.connect(self._on_underflows)
        self.work_view.notice_posted.connect(
            lambda text, kind, actions: self.toasts.show_message(text, kind, actions=actions))
        self.library_view.message_posted.connect(self.toasts.show_message)
        self.work_view.work_converted.connect(self.open_work)
        self.work_view.title_changed.connect(self._on_title_changed)
        self.work_view.fullscreen_requested.connect(self.set_fullscreen)
        self.work_view.tuner_requested.connect(self.show_tuner)
        self.work_view.state_changed.connect(self.sync_checked_actions)
        self.work_view.stages_changed.connect(self.jobs_panel.pipeline_view.refresh)
        self.queue.job_finished.connect(self._on_job_finished)
        self.work_view.sound_packs_needed.connect(self.sound_packs.offer)
        self.sound_packs.installed.connect(self.work_view.refresh_part_renders)
        self.sound_packs.removed.connect(lambda _pack_id: self.work_view.refresh_part_renders())
        self.queue.job_milestone.connect(self.tasks.on_milestone)
        self.queue.job_added.connect(lambda _job: self._update_activity())
        self.queue.job_changed.connect(lambda _job: self._update_activity())

    def toggle_automatic_parallelism(self) -> None:
        """Palette: toggles between automatic and manual parallel jobs (the manual slots are edited in Settings)."""
        is_automatic = self.settings.parallel_mode == resource_budget.AUTOMATIC
        self.settings.parallel_mode = resource_budget.MANUAL if is_automatic else resource_budget.AUTOMATIC
        self.queue.reschedule()
        message = self.tr("Parallel jobs: manual.") if is_automatic else self.tr("Parallel jobs: automatic.")
        self.toasts.show_message(message, "success")

    def choose_theme(self, choice: str) -> None:
        """Apply a theme live and remember it."""
        self.settings.theme = choice
        theme.apply_theme(choice)

    def choose_palette(self, name: str) -> None:
        """Apply a data color palette live and remember it."""
        self.settings.color_palette = name
        theme.apply_palette(name)

    def toggle_colorblind_palette(self) -> None:
        """Palette: toggles the data colors between Standard and Color-blind (Okabe-Ito), live and remembered."""
        is_colorblind = self.settings.color_palette == color_palettes.COLORBLIND
        palette = color_palettes.STANDARD if is_colorblind else color_palettes.COLORBLIND
        self.choose_palette(palette)
        message = self.tr("Colors: standard.") if is_colorblind else self.tr("Colors: colorblind palette.")
        self.toasts.show_message(message, "success")

    def toggle_high_contrast(self) -> None:
        """High contrast for low vision: toggles it live and remembered; it combines with the palette."""
        is_enabled = not self.settings.high_contrast
        self.settings.high_contrast = is_enabled
        theme.apply_high_contrast(is_enabled)
        message = self.tr("High contrast: on.") if is_enabled else self.tr("High contrast: off.")
        self.toasts.show_message(message, "success")

    def cycle_theme(self) -> None:
        """Command palette: moves to the next theme (follow the system, dark, light), live and remembered."""
        choices = theme.THEME_CHOICES
        choice = choices[(choices.index(theme.theme_choice()) + 1) % len(choices)]
        self.choose_theme(choice)
        messages = {theme.SYSTEM: self.tr("Theme: follow the system."), theme.DARK: self.tr("Theme: dark."),
                    theme.LIGHT: self.tr("Theme: light.")}
        self.toasts.show_message(messages[choice], "success")

    def _own_checked_state(self, action_id: str) -> bool | None:
        if action_id == "toggle_automatic_parallelism":
            return self.settings.parallel_mode == resource_budget.AUTOMATIC
        if action_id == "toggle_colorblind_palette":
            return self.settings.color_palette == color_palettes.COLORBLIND
        if action_id == "toggle_high_contrast":
            return self.settings.high_contrast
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
        """Refresh the jobs button, the header indicator and the activity shown on the library cards."""
        active = [job for job in self.queue.jobs if job.is_active]
        running = next((job for job in active if job.status == JobStatus.RUNNING), None)
        self._update_jobs_button(active, running)
        self._update_job_indicator(active, running)
        self.library_view.set_activity(*self._library_activity(active))

    def _update_jobs_button(self, active: list[Job], running: Job | None) -> None:
        """Counter, failure dot and progress ring of the jobs button."""
        failure_dot = theme.DANGER if self.has_unseen_failure and not active else None
        self.header.jobs_button.set_count(len(active), failure_dot)
        self.header.jobs_button.set_progress(self._job_fraction(running) if running is not None else None)

    def _library_activity(self, active: list[Job]) -> tuple[dict[Path, float | None], dict[Path, str]]:
        """Progress per work root, and the title of each work whose first fetch is still running."""
        activity: dict[Path, float | None] = {}
        importing: dict[Path, str] = {}
        known = {entry.root for entry in self.library_view.entries}
        for job in active:
            if job.work_root is None or (job.work_root in activity and job.status != JobStatus.RUNNING):
                continue
            activity[job.work_root] = self._job_fraction(job) if job.status == JobStatus.RUNNING else 0.0
            if job.stage == FETCH_STAGE and job.work_root not in known:
                importing[job.work_root] = job.work_title or job.label
        return activity, importing

    def _update_job_indicator(self, active: list[Job], running: Job | None) -> None:
        """The header indicator: what runs (or waits) with its progress; with nothing active, the failure nobody has
        seen yet; otherwise nothing."""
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
        """The progress of a group if the job is part of one; otherwise, the job's own."""
        group = self.queue.group_of(job)
        return group.overall_fraction() if group is not None else job.overall_fraction()

    def _update_action_state(self) -> None:
        """In the library only the global shortcuts apply: the arrows and Space are left for the grid."""
        is_work = self.stack.currentWidget() is self.work_view
        for action_id, action in self.actions_by_id.items():
            action.setEnabled(is_work or SHORTCUTS_BY_ID[action_id].is_global)

    def _on_title_changed(self, title: str) -> None:
        self.header.set_work_mode(True, title)
        self.setWindowTitle(f"{title} - Zapada Studio")

    def toggle_jobs(self) -> None:
        self.jobs_dock.setVisible(not self.jobs_dock.isVisible())

    def show_jobs(self, job: Job | None = None, open_log: bool = False) -> None:
        self.jobs_dock.show()
        self.jobs_panel.reveal_job(job, open_log)

    def show_pipeline_status(self, root: Path) -> None:
        entry = self._entry_for(Path(root))
        self.jobs_panel.set_work(Path(root), entry.title if entry else "")
        self.jobs_dock.show()

    def _on_jobs_visibility(self, is_visible: bool) -> None:
        """Saves whether the panel stays open, except when full screen or closing hides it."""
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
        self.resizeDocks([self.jobs_dock], [self.settings.jobs_height or DEFAULT_JOBS_HEIGHT], Qt.Orientation.Vertical)

    def show_palette(self) -> None:
        """The palette with the fixed actions and, with a work open, the ones that depend on it (curating Other). It
        is deleted when closed: its own actions live with it."""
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
        """Palette: picks the library folder (projects and quick works) without opening Settings."""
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

    def show_job_problem_report(self, job: Job) -> None:
        """The report dialog with the step that failed or stalled attached (step, engine, processor, last lines)."""
        run_dialog(ProblemReportDialog(self, build_job_context(job, self.queue.clock())))

    def show_tuner(self) -> None:
        if self.tuner_dialog is None:
            self.tuner_dialog = TunerDialog(self.settings, self.audio_input, self)
        self.tuner_dialog.show()
        self.tuner_dialog.raise_()
        self.tuner_dialog.activateWindow()

    def _on_underflows(self, count: int) -> None:
        """Repeated underflows of the track mix: a notice, once per session, that offers a larger buffer."""
        if self.stutter_watch.add(count, time.monotonic()):
            self.toasts.show_message(lambda: self.tr("Playback is stuttering. A larger audio buffer can help."),
                                     "info", self.tr("Audio settings"), lambda: self.show_settings(audio=True))

    def show_settings(self, calibrate: bool = False, tap_calibrate: bool = False, audio: bool = False) -> None:
        dialog = SettingsDialog(self.settings, self, self.audio_input, self.sound_packs, self.update_controller,
                                audio_output=self.track_mixer)
        if audio:
            QTimer.singleShot(0, dialog.show_audio_section)
        if calibrate:
            QTimer.singleShot(0, dialog.calibrate_latency)
        if tap_calibrate:
            QTimer.singleShot(0, dialog.calibrate_latency_by_tapping)
        if not run_dialog(dialog):
            return
        has_language_changed = dialog.save()
        if dialog.has_library_changed:
            self.library_view.refresh()
        self.apply_settings(has_language_changed)

    def apply_settings(self, has_language_changed: bool) -> None:
        """Put the saved settings into effect: queue, actions, language, keyboard and audio input."""
        self.queue.reschedule()
        if self.settings.grouping != read_grouping_settings():
            self.settings.publish_grouping()
            self.work_view.apply_grouping()
        self.sync_checked_actions()
        if has_language_changed:
            install_language(self.settings.language)
        self.work_view.set_keyboard_placement(self.settings.fullscreen_keyboard)
        self.work_view.apply_viewer_settings()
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
            logger.error("Could not open the work %s: %s", root, error)
            QMessageBox.warning(self, self.tr("Open work"), self.tr("Could not open the work:\n{error}").format(
                error=exception_text(error)))
            return
        try:
            library.record_work_opened(Path(root))
        except (OSError, CodedError) as error:
            logger.warning("Could not record when the work %s was opened: %s", root, error)
        self.stack.setCurrentWidget(self.work_view)
        self.queue.set_priority_root(self.work_view.paths.root)
        self.jobs_panel.set_work(self.work_view.paths.root, str(self.work_view.work_document.get("title") or ""))
        self._update_action_state()
        self.sync_checked_actions()

    def delete_work(self, root: Path) -> None:
        """Sends a work to the system trash: it refuses if it has running jobs, closes it if it is open and clears
        what was remembered about it."""
        root = Path(root)
        entry = self._entry_for(root)
        title = entry.title if entry else root.name
        if self.queue.has_active_jobs(root):
            # The message reads whole without its title, which macOS does not show.
            QMessageBox.information(self, self.tr("Delete work"), self.tr(
                "\"{title}\" cannot be deleted while it has jobs in progress. Wait for them to finish or cancel them "
                "first.").format(title=title))
            return
        if not confirm_work_deletion(title, self):
            return
        is_open = self.work_view.paths is not None and self.work_view.paths.root == root.resolve()
        if is_open:
            self.show_library()
        try:
            library.trash_work(root, move_path_to_trash)
        except (library.LibraryError, OSError) as error:
            logger.error("Could not send the work %s to the trash: %s", root, error)
            self.toasts.show_message(
                lambda failure=error: self.tr("Could not move \"{title}\" to the trash: {error}").format(
                    title=title, error=exception_text(failure)), "error")
            return
        self.settings.forget_work(root)
        self.tasks.forget_root(root)
        self.library_view.refresh()
        self.toasts.show_message(self.tr("\"{title}\" moved to the trash.").format(title=title), "info")

    def _entry_for(self, root: Path) -> library.WorkEntry | None:
        return next((entry for entry in self.library_view.entries if entry.root == root), None)

    def edit_work(self, root: Path) -> None:
        """Changes the title and artist of the work (in work.json)."""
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
            logger.error("Could not change the title of %s: %s", root, error)
            self.toasts.show_message(lambda failure=error: self.tr("Could not save the changes: {error}").format(
                error=exception_text(failure)), "error")
            return
        self.library_view.refresh()

    def recreate_work(self, root: Path) -> None:
        """Imports the work again from its original source (link or local file) and runs the whole pipeline; what
        existed is copied beforehand to Transcription/backups. Without the source it does nothing and explains
        why."""
        root = Path(root)
        entry = self._entry_for(root)
        title = entry.title if entry else root.name
        title_box = self.tr("Recreate work")
        if self.queue.has_active_jobs(root):
            QMessageBox.information(self, title_box, self.tr(
                "\"{title}\" cannot be recreated while it has jobs in progress. Wait for them to finish or cancel "
                "them first.").format(title=title))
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
        fetch = self.runner.request(root, FETCH_STAGE, document)
        job = self.queue.enqueue(self.tr("Recreate: {name}").format(name=title), fetch.arguments, root, "fetch",
                                 fetch.before_start, title)
        request = NewWorkRequest(source, title, library.is_quick_work(root), kind=work_kind(document),
                                 is_video_wanted=pipeline.is_video_wanted(document),
                                 is_lyrics_wanted=pipeline.is_lyrics_wanted(document),
                                 is_others_separation_wanted=pipeline.is_others_separation_wanted(document),
                                 is_singing_wanted=pipeline.is_singing_wanted(document))
        self.tasks.begin_import_session(request, title, root, job)

    def export_score(self, root: Path, extension: str) -> None:
        """Exports the score from the library card with the same flow as the work bar."""
        entry = self._entry_for(Path(root))
        self.score_actions.export(Path(root), entry.title if entry else Path(root).name, ScoreFormat(extension))

    def start_new_from_url(self) -> None:
        self._ask_new_work(is_url=True)

    def start_open_local(self) -> None:
        path = ask_open_file(self, self.settings, FileKind.MEDIA, self.tr("Open local file"), media_file_filters())
        if path is not None:
            self._ask_new_work(is_url=False, source=str(path))

    def start_import_package(self) -> None:
        """Import a `.zapada` package: creates the work in the library and, if it came without audio,
        downloads the audio from the saved link with the usual fetch step."""
        path = ask_open_file(self, self.settings, FileKind.DOCUMENT, self.tr("Import work package"),
                             self.tr("Zapada work package (*.zapada)"))
        if path is not None:
            self.import_package_file(path)

    def bring_to_front(self) -> None:
        """Brings the window up from wherever it is (minimized, behind others, another desktop)."""
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        QApplication.alert(self)

    def open_external_paths(self, paths: Sequence[str]) -> None:
        """Files the system handed to the app ("open with", or a second launch passing them to this instance): the
        window comes to the front; a `.zapada` package is imported, the first media file opens the new work dialog."""
        self.bring_to_front()
        for path in paths:
            if path.lower().endswith(".zapada"):
                self.import_package_file(Path(path))
                return
            if has_media_suffix(path):
                self._ask_new_work(is_url=False, source=path)
                return

    def import_package_file(self, source: Path) -> None:
        """Unpacks the package in a background thread (it can carry audio and separated tracks): the window stays
        alive and a fixed notice says it is importing until it finishes."""
        if self.package_import_task.is_running:
            self.toasts.show_message(self.tr("A package is already being imported. Wait for it to finish."), "info")
            return
        self._package_import_toast = self.toasts.show_message(
            self.tr("Importing the package \"{name}\"...").format(name=source.stem), "info")
        self._package_import_toast.keep_open()
        self.package_import_task.start(self._read_package, source)

    @staticmethod
    def _read_package(source: Path) -> ImportedPackage | CodedError:
        """In the background thread: the error with a code travels as a result to keep its code and its data."""
        try:
            return import_package(source)
        except CodedError as error:
            logger.error("Could not import the package %s: %s", source, error)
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
            self.tasks.start_task(self.runner.stage_task(outcome.root, FETCH_STAGE,
                                                         outcome.manifest.title or outcome.root.name))

    def _fail_package_import(self, message: str) -> None:
        self._close_package_import_toast()
        QMessageBox.warning(self, self.tr("Import work package"), message)

    def _close_package_import_toast(self) -> None:
        toast, self._package_import_toast = self._package_import_toast, None
        if toast is not None:
            toast.dismiss()

    def start_search_youtube(self) -> None:
        """Palette: the new work dialog with the cursor in the YouTube search box."""
        self._ask_new_work(is_url=True, focus_search=True)

    def _ask_new_work(self, is_url: bool, source: str = "", focus_search: bool = False) -> None:
        dialog = NewWorkDialog(source, is_url, self)
        dialog.offer_others_separation(self.settings.is_on_cpu, self.settings.is_others_separation_on_cpu)
        if focus_search and dialog.search_panel is not None:
            dialog.search_panel.search_edit.setFocus()
        if not run_dialog(dialog):
            return
        request = dialog.request()
        title = self.tr("New work")
        if not request.source:
            QMessageBox.warning(self, title, self.tr("To create a new work, paste a URL or choose a file."))
            return
        if classify_url(request.source) == UrlKind.COLLECTION:
            QMessageBox.warning(self, title, self.tr(
                "Only one song at a time can be imported. Paste the link of a single song, not of a playlist, "
                "an album or an artist."))
            return
        self.tasks.start_import(request)

    def _on_job_finished(self, job: Job) -> None:
        self._notify_job_end(job)
        self.tasks.advance(job)
        if self.library_view.isVisible():
            self.library_view.refresh()  # the card shows what the step wrote (notes, thumbnail)

    def _notify_job_end(self, job: Job) -> None:
        """With the panel in view the toast is redundant (and would cover the cards): the panel already shows how the
        job ended. A step that failed for a missing program always offers to install it."""
        addon = ADDON_FOR_ERROR.get(job.error.code) if job.status == JobStatus.FAILED else None
        if addon is not None:
            self.offer_addon(addon)
        is_panel_visible = self.jobs_dock.isVisible()
        if job.status == JobStatus.FAILED and not is_panel_visible:
            self.has_unseen_failure = True
            self.failed_job = job
            self._update_activity()
            self.toasts.show_message(self.tr("Job failed: {label}").format(label=job.label), "error",
                                     self.tr("Show details"), lambda: self.show_jobs(job))
        elif job.status == JobStatus.DONE and not is_panel_visible:
            self.toasts.show_message(self.tr("Job finished: {label}").format(label=job.label), "success")

    def offer_addon(self, addon: str) -> None:
        name = ADDON_NAMES[addon]
        toast = self.toasts.show_message(
            self.tr("{name} is needed for this step and is not installed. Zapada Studio can install it for you.")
            .format(name=name), "info", self.tr("Install {name}").format(name=name),
            lambda: self.install_addon(addon))
        toast.keep_open()

    def install_addon(self, addon: str) -> Job | None:
        """Queues the install of an add-on; one whose terms must be accepted (the CHiAKi voice) asks for them first
        and is not installed if the person declines (None)."""
        arguments = ["install-addon", addon]
        if addon == addons.OPENUTAU:
            if not confirm_singing_terms(self.settings, self):
                return None
            arguments = install_voice_arguments()
        return self.queue.enqueue(self.tr("Install {name}").format(name=ADDON_NAMES[addon]), arguments,
                                  stage="install-addon")

    def start_installed_app_tasks(self) -> None:
        """What only an installed app does when it starts: the AppImage adds itself to the applications menu, the
        first start downloads the AI engine, and new releases are looked for once a day."""
        if installers.ensure_appimage_desktop_entry():
            self.toasts.show_message(self.tr("Zapada Studio was added to the applications menu."), "success")
        languages = interface_languages(self.settings.language)
        if engine_setup.needs_engine_scan():
            # The window reads what is installed in the background ("Checking...") and closes if nothing is to do.
            self.show_engine_setup(languages, is_checking=True)
        elif engine_setup.setup_mode(languages) is not None:
            self.show_engine_setup(languages)
        if bundle.is_bundled():
            self.update_controller.start()

    def show_no_gpu_notice(self) -> Toast | None:
        """Tells once that the engines run on the processor (much slower) and offers the fast separation quality; it
        stays until it is dismissed. The first start window says it too and then counts as the notice."""
        if self.settings.is_no_gpu_notice_seen or not self.settings.is_on_cpu or self.findChildren(EngineSetupDialog):
            return None
        self.settings.is_no_gpu_notice_seen = True
        actions = []
        if self.settings.separation_quality != engine_options.FAST:
            actions.append((self.tr("Use Fast separation quality"), self.use_fast_separation_quality))
        toast = self.toasts.show_message(
            self.tr("The engines will run on the processor, which is much slower than on a graphics card: separating a "
                    "song can take many minutes."), "info", actions=actions)
        toast.keep_open()
        return toast

    def use_fast_separation_quality(self) -> None:
        self.settings.separation_quality = engine_options.FAST
        self.settings.store.sync()
        self.toasts.show_message(self.tr("Separation quality is now Fast. You can change it in Settings."), "success")

    def show_engine_setup(self, languages: Sequence[str] = (), is_checking: bool = False) -> EngineSetupDialog:
        dialog = EngineSetupDialog(self.queue, self, languages=languages, settings=self.settings,
                                   is_checking=is_checking)
        dialog.folders_changed.connect(self.library_view.refresh)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        logger.info("First start: the AI engine window is open")
        return dialog

    def save_window_placement(self) -> None:
        """Remembers whether the window is maximized and, when it is not, where it is."""
        self.settings.is_window_maximized = self.isMaximized()
        if not (self.isMaximized() or self.isFullScreen()):
            geometry = self.geometry()
            self.settings.window_geometry = (geometry.x(), geometry.y(), geometry.width(), geometry.height())

    def available_screen_area(self) -> QRect:
        """The usable area (without panels) of the screen the window is on, or of the primary one."""
        screen = self.screen() or QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else QRect(QPoint(0, 0), DEFAULT_WINDOW_SIZE)

    def show_in_place(self) -> None:
        """Shows the window as the user left it: maximized (the first launch) or at the saved geometry kept inside
        the screen, centered when there is none."""
        available = self.available_screen_area()
        saved = self.settings.window_geometry
        if saved is None:
            self.setGeometry(centered_in(DEFAULT_WINDOW_SIZE, available, self.minimumSizeHint()))
        else:
            self.setGeometry(clamp_to_screen(QRect(*saved), available, self.minimumSizeHint()))
        if self.settings.is_window_maximized:
            self.showMaximized()
        else:
            self.show()

    def center_on_screen(self) -> None:
        """Centers the window, with the size it has, on its screen."""
        self.setGeometry(centered_in(self.size(), self.available_screen_area(), self.minimumSizeHint()))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() != QEvent.Type.WindowStateChange or not isinstance(event, QWindowStateChangeEvent):
            return
        was_maximized = bool(event.oldState() & Qt.WindowState.WindowMaximized)
        is_normal = not self.windowState() & (Qt.WindowState.WindowMaximized | Qt.WindowState.WindowFullScreen)
        if was_maximized and is_normal and self.isVisible():
            self.center_on_screen()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.queue.has_active_jobs():
            answer = QMessageBox.question(
                self, self.tr("Quit"), self.tr("There are jobs in progress. Quitting cancels them. Quit anyway?")
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.update_controller.cancel_restart()
                event.ignore()
                return
            self.queue.cancel_all()
        if self.jobs_dock.isVisible() and not self.work_view.is_fullscreen:
            self.settings.jobs_height = self.jobs_dock.height()
        self._is_closing = True
        self.save_window_placement()
        self.library_view.thumbnails.stop()
        self.work_view.shutdown()
        if self.tuner_dialog is not None:
            self.tuner_dialog.close()
        self.audio_input.close()
        wait_for_background_work()
        shutdown_process_pool()
        self.update_controller.apply_on_quit()
        super().closeEvent(event)


def reveal_window(window: MainWindow, splash: SplashWindow, progress: StartupProgress) -> None:
    """Shows the finished window and takes the splash away (in that order: the screen is never left empty)."""
    window.show_in_place()
    splash.close()
    progress.finish()


def run_main_window(application: QApplication, instance: InstanceServer, paths: list[str], progress: StartupProgress,
                    splash: SplashWindow) -> int:
    """Builds the window and runs the app, once startup.run has the application, the single instance and the splash.
    The splash closes when the window shows; the style sheet goes on the finished window (theme.apply_theme)."""
    application.aboutToQuit.connect(shutdown_process_pool)
    kill_children_with_app()
    install_main_thread_collector(application)
    progress.enter(StartupPhase.READING_SETTINGS)
    settings = AppSettings()
    progress.enter(StartupPhase.PREPARING_WORKERS)
    start_process_pool()
    window = MainWindow(settings, progress=progress)
    instance.setParent(window)
    instance.activation_requested.connect(window.open_external_paths)
    progress.enter(StartupPhase.APPLYING_THEME)
    theme.apply_style_sheet(application)
    reveal_window(window, splash, progress)
    window.start_installed_app_tasks()
    if paths:
        QTimer.singleShot(0, lambda: window.open_external_paths(paths))
    window.show_no_gpu_notice()
    window.work_view.live_piano.start_loading()
    window.work_view.live_voices.enable()
    # What exists at startup (modules, the window and its views) lives for the whole run: frozen, the full collection
    # only walks what was created afterwards.
    gc.collect()
    gc.freeze()
    return application.exec()
