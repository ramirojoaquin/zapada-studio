"""The first start window of the installed app: it says which graphics card it found and how much the AI engine and
everything the first song needs (models, Whisper, the alignment models of the interface language, MuseScore and
Audiveris) download and take on disk, and starts the download on its own (zapada.runtime.engine_setup, as a job of the
queue), with one progress bar. An app that already has the engine only downloads what is missing, in this same window;
after an update it says it updates the engine and how much the wheels that changed weigh (often a few MB). What to do is
always worked out in the background: when the installed engine has to be read package by package (the first update
from 0.3.3 or before) the window says it is checking it meanwhile, and closes by itself if nothing is to do.

On a first install the window also offers the instrument sound packs (`sound_packs` of the plan): what they are for,
one checkbox per pack with its name and size, all checked, and the total selected. The download waits for the person:
"Install" downloads the engine and then the checked packs in the same job (`--sounds`), "Install without sounds"
downloads only the engine (the packs keep their on-demand offers and Settings).
An update or a top-up does not offer them again.

Under the bar it says which step runs ("Download the AI engine") and, under it, the step's figures: the amount
downloaded of the total, the speed and the time left ("Downloading 1.2 of 3.3 GB  ·  4.8 MB/s  ·  7:17 left"); the
files linked, the packages installed or the modules checked, of the total ("Package 3 of 12"), with the time the step
has been running ("0:42 elapsed"). The third line is what the step is doing now in plain words, from the phase it
announced ("Loading PyTorch...", "Testing the graphics card...", "Putting the new engine in place...") or, without
one, what it works on: the largest file in flight and how many more ("torch.whl and 2 more"), the packages being
installed or the module being checked. A thin bar under the main one follows the current step alone: its fraction when
it knows it and the same sweep as the import window's steps when it does not, and the elapsed time ticks every second,
so the window never looks parked. If the graphics card does not answer the check, the message says the processor
engine is being installed instead. The names of all the downloads go to the readable log the job keeps on disk
(`<data>/logs`), and a failure shows where it is. The window grows with these lines and shrinks back
(`ContentHeight`), so no line is cut at any scale or in any language.

"Later" stops the download (what was downloaded stays and the next start resumes it); "Hide" closes the window and the
job goes on in the Jobs panel. Without disk space it says so and does not start. When the job ends the window closes by
itself, unless there is something to tell: the engine fell back to the processor, or an alignment model, an add-on
or a sound pack could not be downloaded (the engine works; the next start tries again, except the sounds, which Settings
downloads). A failure shows the error with "Try again".
The app is usable behind it: playback, MIDI and digital scores need no engine.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path

from PySide6.QtCore import QLocale, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app import i18n
from zapada.app.settings import AppSettings
from zapada.app.tasks.error_messages import error_text
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus, StepProgress
from zapada.app.tasks.progress_track import ProgressTrack
from zapada.app.tasks.sound_packs import pack_name
from zapada.app.tasks.stall_reasons import describe_phase
from zapada.app.tasks.step_labels import format_download_progress, format_progress_detail, format_remaining, step_label
from zapada.app.ui import theme
from zapada.app.ui.content_height import ContentHeight
from zapada.app.ui.display_format import format_clock
from zapada.app.ui.workers import LatestTask
from zapada.runtime import (
    addons,
    data_folders,
    engine_environment,
    engine_options,
    engine_setup,
    first_start_downloads,
    locations,
    sound_downloads,
)

INSTALL_STAGE = "install-engines"
BYTES_PER_GB = 1_000_000_000
BYTES_PER_MB = 1_000_000
PROGRESS_STEPS = 1000
ELAPSED_TICK_MILLISECONDS = 1000
STEP_TRACK_HEIGHT = 4

PlanReader = Callable[[], dict | None]
StateReader = Callable[[], dict | None]
FolderPicker = Callable[[QWidget, str, Path], Path | None]


def pick_folder(parent: QWidget, caption: str, start: Path) -> Path | None:
    """Asks for an existing folder; None if cancelled."""
    chosen = QFileDialog.getExistingDirectory(parent, caption, str(start))
    return Path(chosen) if chosen else None


def read_plan(languages: Sequence[str] = ()) -> dict | None:
    """The plan of the install, or of the top-up when the engine is already there (the payload says which); None when
    there is nothing to do. Runs outside the interface thread: it may read every package of the installed engine."""
    mode = engine_setup.setup_mode(languages)
    if mode is None:
        return None
    if mode == engine_setup.INSTALL_MODE:
        plan = engine_setup.make_plan(languages=languages).to_payload()
        if not plan.get("is_update"):
            plan["sound_packs"] = missing_sound_packs()
        return plan
    return engine_setup.make_top_up_plan(languages).to_payload()


def missing_sound_packs() -> list[dict]:
    """The sound packs the window offers on a first install: each with its id and the bytes still to download."""
    packs = sound_downloads.load_packs().values()
    return [{"id": pack.id, "size": sum(item.size for item in missing)}
            for pack in packs if (missing := sound_downloads.missing_files(pack))]


def interface_languages(setting: str) -> list[str]:
    """The languages whose alignment model is wanted: the interface language and, when it follows the system, the
    system's own (a language the app has no translation of may still have an alignment model)."""
    languages = [i18n.resolve_language(setting)]
    if setting == i18n.SYSTEM_LANGUAGE and (system := i18n.system_ui_languages()):
        languages.append(system[0])
    return languages


def format_size(size: int) -> str:
    """Bytes as GB with one decimal (MB below 1 GB), with the decimal separator of the language."""
    locale = QLocale()
    if size >= BYTES_PER_GB:
        return f"{locale.toString(size / BYTES_PER_GB, 'f', 1)} GB"
    return f"{locale.toString(max(1, round(size / BYTES_PER_MB)))} MB"


class EngineSetupDialog(QDialog):
    folders_changed = Signal()

    def __init__(self, queue: JobQueue, parent: QWidget | None = None, plan_reader: PlanReader | None = None,
                 state_reader: StateReader = engine_setup.read_state, languages: Sequence[str] = (),
                 settings: AppSettings | None = None, folder_picker: FolderPicker = pick_folder,
                 offers_folders: bool | None = None, is_checking: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("EngineSetupDialog")
        self.setWindowTitle(self.tr("AI engine"))
        self.setMinimumWidth(520)
        self.queue = queue
        self.state_reader = state_reader
        self.folder_picker = folder_picker
        self.languages = list(languages)
        self.settings = settings
        self.job: Job | None = None
        self.plan: dict | None = None
        self.message = QLabel(self.tr("Checking the installed AI engine...") if is_checking
                              else self.tr("Looking at your computer..."))
        self.message.setWordWrap(True)
        self.message.setObjectName("EngineSetupMessage")
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setObjectName("EngineSetupNotice")
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.notice.hide()
        self.fallback: tuple[str, str] | None = None
        self.has_announced_fallback = False
        self.is_fast_quality_set = False
        self.slow_notice = QLabel()
        self.slow_notice.setWordWrap(True)
        self.slow_notice.setObjectName("EngineSetupSlowNotice")
        self.slow_notice.hide()
        self.fast_button = QPushButton(self.tr("Use Fast separation quality"))
        self.fast_button.setToolTip(self.tr("Separate with a single pass of each model: much quicker, a little less "
                                            "careful. You can change it in Settings."))
        self.fast_button.clicked.connect(self.use_fast_quality)
        self.fast_button.hide()
        self._build_sound_controls()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.step_track = ProgressTrack(STEP_TRACK_HEIGHT)
        self.step_track.setObjectName("EngineSetupStepTrack")
        self.step_track.hide()
        self.elapsed_timer = QTimer(self)
        self.elapsed_timer.setInterval(ELAPSED_TICK_MILLISECONDS)
        self.elapsed_timer.timeout.connect(self._tick)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setObjectName("EngineSetupDetail")
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail.hide()
        self.later_button = QPushButton(self.tr("Later"))
        self.later_button.setToolTip(self.tr("Stop the download: it resumes the next time Zapada Studio starts"))
        self.later_button.clicked.connect(self.stop_for_later)
        self.install_button = QPushButton(self.tr("Install"))
        self.install_button.setObjectName("EngineSetupInstall")
        self.install_button.setDefault(True)
        self.install_button.clicked.connect(self.start_install)
        self.install_button.hide()
        self.install_without_sounds_button = QPushButton(self.tr("Install without sounds"))
        self.install_without_sounds_button.setObjectName("EngineSetupInstallWithoutSounds")
        self.install_without_sounds_button.setToolTip(self.tr(
            "Install only the AI engine: you can download the sounds later from Settings or when a track needs one"))
        self.install_without_sounds_button.clicked.connect(self.install_without_sounds)
        self.install_without_sounds_button.hide()
        self.hide_button = QPushButton(self.tr("Hide"))
        self.hide_button.setToolTip(self.tr("Keep downloading in the Jobs panel"))
        self.hide_button.clicked.connect(self.accept)
        self.retry_button = QPushButton(self.tr("Try again"))
        self.retry_button.clicked.connect(self.start_install)
        self.retry_button.hide()
        self.close_button = QPushButton(self.tr("Close"))
        self.close_button.clicked.connect(self.accept)
        self.close_button.hide()
        self._build_folder_controls(data_folders.is_chosen() is False if offers_folders is None else offers_folders)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        for button in (self.later_button, self.install_without_sounds_button, self.install_button, self.retry_button,
                       self.hide_button, self.close_button):
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(self.message)
        layout.addWidget(self.notice)
        layout.addWidget(self.slow_notice)
        layout.addWidget(self.fast_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.sounds_panel)
        layout.addWidget(self.progress)
        layout.addWidget(self.step_track)
        layout.addWidget(self.detail)
        layout.addWidget(self.advanced_button)
        layout.addWidget(self.advanced_panel)
        layout.addLayout(buttons)
        self.content_height = ContentHeight(self)
        self.queue.job_changed.connect(self._on_job_changed)
        self.queue.job_finished.connect(self._on_job_finished)
        self.plan_task = LatestTask("plan the AI engine download", self)
        self.plan_task.finished.connect(self._on_plan)
        self.plan_task.failed.connect(self._on_plan_failed)
        self.plan_task.start(plan_reader or partial(read_plan, self.languages))

    def _build_sound_controls(self) -> None:
        """"Instrument sounds": what the packs are for, a checkbox per pack and the total selected. Hidden until the
        plan says the packs are offered (a first install)."""
        self.sound_boxes: dict[str, QCheckBox] = {}
        self.sound_sizes: dict[str, int] = {}
        self.sounds_panel = QWidget()
        self.sounds_panel.setObjectName("EngineSetupSounds")
        panel = QVBoxLayout(self.sounds_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.setSpacing(theme.SPACE_2)
        heading = QLabel(self.tr("Instrument sounds"))
        heading.setObjectName("Caption")
        explanation = QLabel(self.tr("Real recorded instruments so every track can sound with its own instrument "
                                     "when you listen to it as MIDI, play along, or solo a percussion instrument. "
                                     "Without them, tracks play with a basic synthesized sound until you download "
                                     "them."))
        explanation.setWordWrap(True)
        explanation.setObjectName("EngineSetupSoundsExplanation")
        panel.addWidget(heading)
        panel.addWidget(explanation)
        self.sounds_list = QVBoxLayout()
        self.sounds_list.setSpacing(theme.SPACE_1)
        panel.addLayout(self.sounds_list)
        self.sounds_total = QLabel()
        self.sounds_total.setObjectName("EngineSetupSoundsTotal")
        self.sounds_total.setWordWrap(True)
        panel.addWidget(self.sounds_total)
        self.sounds_panel.hide()

    def _offer_sounds(self, packs: Sequence[dict]) -> None:
        """Shows one checked box per pack (the plan's `sound_packs`) and waits for "Install" or "Install without
        sounds"."""
        for pack in packs:
            box = QCheckBox(f"{pack_name(pack['id'])} ({format_size(pack['size'])})")
            box.setObjectName(f"EngineSetupSound-{pack['id']}")
            box.setChecked(True)
            box.toggled.connect(self._refresh_sounds_total)
            self.sound_boxes[pack["id"]] = box
            self.sound_sizes[pack["id"]] = pack["size"]
            self.sounds_list.addWidget(box)
        self._refresh_sounds_total()
        self.sounds_panel.show()
        self.progress.hide()
        self.later_button.hide()
        self.hide_button.hide()
        self.install_without_sounds_button.show()
        self.install_button.show()

    def selected_sound_packs(self) -> list[str]:
        return [pack_id for pack_id, box in self.sound_boxes.items() if box.isChecked()]

    def selected_sounds_bytes(self) -> int:
        return sum(self.sound_sizes[pack_id] for pack_id in self.selected_sound_packs())

    def has_space_for_selection(self) -> bool:
        """Whether the disk holds what the plan needs plus the packs that are checked."""
        return self.plan["free_bytes"] >= self.needed_bytes() + self.selected_sounds_bytes()

    def needed_bytes(self) -> int:
        """What the engine needs on disk (the same sum as `engine_setup.Plan.needed_bytes`), without the sounds."""
        return self.plan["download_bytes"] + self.plan["installed_bytes"] + engine_setup.FREE_SPACE_MARGIN_BYTES

    def _refresh_sounds_total(self) -> None:
        size = self.selected_sounds_bytes()
        if not self.has_space_for_selection():
            needed = self.needed_bytes() + size
            text = self.tr("There is not enough free disk space for these sounds: {needed} needed, {free} free. "
                           "Uncheck some or install without sounds.").format(
                needed=format_size(needed), free=format_size(self.plan["free_bytes"]))
        elif size:
            text = self.tr("{size} selected").format(size=format_size(size))
        else:
            text = self.tr("Nothing selected")
        self.sounds_total.setText(text)
        self.install_button.setEnabled(self.has_space_for_selection())

    def install_without_sounds(self) -> None:
        for box in self.sound_boxes.values():
            box.setChecked(False)
        self.start_install()

    def _build_folder_controls(self, is_offered: bool) -> None:
        """"Advanced": the library folder and the temporary files folder, hidden so the default path stays one click.
        Choosing a folder saves it to config.toml right away (the download goes to the data folder, which these do
        not change). Offered only when nobody chose them yet (the Windows installer may have)."""
        self.advanced_button = QPushButton(self.tr("Advanced"))
        self.advanced_button.setObjectName("EngineSetupAdvanced")
        self.advanced_button.setCheckable(True)
        self.advanced_button.setFlat(True)
        self.advanced_button.setToolTip(self.tr("Choose where your projects and the temporary files go"))
        self.advanced_panel = QWidget()
        self.advanced_panel.setObjectName("EngineSetupAdvancedPanel")
        panel = QVBoxLayout(self.advanced_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        self.library_edit, self.library_button = self._add_folder_row(
            panel, self.tr("Projects folder"), locations.library_dir(), "Library", self.choose_library_folder)
        self.cache_edit, self.cache_button = self._add_folder_row(
            panel, self.tr("Temporary files folder"), locations.resolve(locations.CACHE), "Cache",
            self.choose_cache_folder)
        self.advanced_panel.setVisible(False)
        self.advanced_button.setVisible(is_offered)
        self.advanced_button.toggled.connect(self.advanced_panel.setVisible)

    def _add_folder_row(self, panel: QVBoxLayout, label: str, folder: Path, name: str,
                        choose: Callable[[], None]) -> tuple[QLineEdit, QPushButton]:
        caption = QLabel(label)
        caption.setObjectName("Caption")
        edit = QLineEdit(str(folder))
        edit.setReadOnly(True)
        edit.setObjectName(f"EngineSetup{name}Edit")
        button = QPushButton(self.tr("Choose..."))
        button.setObjectName(f"EngineSetup{name}Button")
        button.clicked.connect(choose)
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        row.addWidget(button)
        panel.addWidget(caption)
        panel.addLayout(row)
        return edit, button

    def choose_library_folder(self) -> None:
        folder = self.folder_picker(self, self.tr("Choose the projects folder"), locations.library_dir())
        if folder is not None:
            data_folders.configure_data_folders(folder, None)
            self.library_edit.setText(str(locations.library_dir()))
            self.folders_changed.emit()

    def choose_cache_folder(self) -> None:
        folder = self.folder_picker(self, self.tr("Choose the temporary files folder"),
                                    locations.resolve(locations.CACHE))
        if folder is not None:
            data_folders.configure_data_folders(None, folder)
            self.cache_edit.setText(str(locations.resolve(locations.CACHE)))
            self.folders_changed.emit()

    def _on_plan(self, plan: dict | None) -> None:
        if plan is None:
            self.accept()
            return
        self.plan = plan
        sizes = {"download": format_size(plan["download_bytes"]), "disk": format_size(plan["disk_bytes"])}
        if plan.get("mode") == engine_setup.TOP_UP_MODE:
            text = self.tr("Zapada Studio downloads what is still missing so your first song starts right away: "
                           "{download} to download, {disk} on disk.").format(**sizes)
        elif plan.get("is_update") and not plan["download_bytes"]:
            text = self.tr("Zapada Studio updates its AI engine for this version, with nothing to download.")
        elif plan.get("is_update"):
            text = self.tr("Zapada Studio updates its AI engine for this version: {download} to download.").format(
                **sizes)
        elif plan["backend"] == engine_setup.gpu_probe.CPU:
            text = self.tr("Zapada Studio downloads its AI engine for the processor: {download} to download, "
                           "{disk} on disk.").format(**sizes)
        else:
            text = self.tr("We found your {gpu}. Zapada Studio downloads its AI engine: {download} to download, "
                           "{disk} on disk.").format(gpu=plan["gpu_name"] or plan["backend"].upper(), **sizes)
        self.message.setText(text)
        # An update keeps the card the install already told about: no notice repeats it.
        if plan.get("fallback_reason") and not plan.get("is_update"):
            self.fallback = (plan["fallback_reason"], plan.get("gpu_name", ""))
        if not plan.get("is_update") and (plan.get("backend") == engine_setup.gpu_probe.CPU
                                          or plan.get("fallback_reason")
                                          or (self.settings is not None and self.settings.is_on_cpu)):
            self._show_slow_notice()
        if not plan["has_space"]:
            needed = plan["download_bytes"] + plan["installed_bytes"]
            self._show_notice(self.tr("There is not enough free disk space: {needed} needed, {free} free. Free some "
                                      "space and start Zapada Studio again.").format(
                needed=format_size(needed), free=format_size(plan["free_bytes"])))
            self._show_final_buttons()
            return
        if plan.get("sound_packs"):
            self._offer_sounds(plan["sound_packs"])
            return
        self.start_install()

    def _on_plan_failed(self, message: str) -> None:
        self.message.setText(self.tr("Could not prepare the AI engine download: {error}").format(error=message))
        self._show_final_buttons()

    def fallback_reason_text(self, reason: str) -> str:
        reasons = {
            "old-driver": self.tr("its driver is too old; update it to use the card"),
            "old-gpu": self.tr("it is too old for PyTorch"),
            "no-kfd-access": self.tr("your user is not in the render group"),
            "unsupported-gfx": self.tr("PyTorch has no engine for this AMD family"),
            "unsupported-intel": self.tr("PyTorch supports only Intel Arc graphics"),
            "check-failed": self.tr("it did not answer the test"),
        }
        return reasons.get(reason, reason)

    def slow_notice_text(self) -> str:
        """One paragraph: why the card is not used, when there is a reason, and then once what the processor means."""
        if self.fallback is None:
            return self.tr("The engines will run on the processor, which is much slower than on a graphics card: "
                           "separating a song can take many minutes.")
        reason, gpu_name = self.fallback
        return self.tr("We could not use your graphics card {gpu} ({reason}). The engines will run on the processor, "
                       "which is much slower than on a graphics card: separating a song can take many minutes.").format(
            gpu=gpu_name, reason=self.fallback_reason_text(reason))

    def fast_quality_text(self) -> str:
        if self.fallback is None:
            return self.tr("Separation quality is now Fast. You can change it in Settings.")
        reason, gpu_name = self.fallback
        return self.tr("We could not use your graphics card {gpu} ({reason}). Separation quality is now Fast. You can "
                       "change it in Settings.").format(
            gpu=gpu_name, reason=self.fallback_reason_text(reason))

    def install_arguments(self) -> list[str]:
        if self.plan and self.plan.get("mode") == engine_setup.TOP_UP_MODE:
            arguments = ["--top-up"]
        else:
            arguments = ["--variant", self.plan["variant"] if self.plan else "auto"]
        sounds = self.selected_sound_packs()
        return [INSTALL_STAGE, *arguments, *(["--languages", ",".join(self.languages)] if self.languages else []),
                *(["--sounds", ",".join(sounds)] if sounds else [])]

    def start_install(self) -> None:
        self.retry_button.hide()
        self.close_button.hide()
        self.install_button.hide()
        self.install_without_sounds_button.hide()
        self.sounds_panel.hide()
        self.later_button.show()
        self.hide_button.show()
        self.progress.show()
        self.progress.setRange(0, PROGRESS_STEPS)
        self.progress.setValue(0)
        self.has_announced_fallback = False
        self.step_track.set_state(None)
        self.step_track.show()
        self.elapsed_timer.start()
        is_top_up = bool(self.plan) and self.plan.get("mode") == engine_setup.TOP_UP_MODE
        if is_top_up:
            title = self.tr("Download the missing models")
        elif self.plan and self.plan.get("is_update"):
            title = self.tr("Update the AI engine")
        else:
            title = self.tr("Install the AI engine")
        self.job = self.queue.enqueue(title, self.install_arguments(), stage=INSTALL_STAGE)

    def stop_for_later(self) -> None:
        if self.job is not None and self.job.is_active:
            self.queue.cancel(self.job)
        self.reject()

    def _on_job_changed(self, job: Job) -> None:
        if job is not self.job:
            return
        fraction = job.overall_fraction()
        if fraction is not None:
            self.progress.setValue(round(fraction * PROGRESS_STEPS))
        if engine_setup.CPU_FALLBACK_MILESTONE in job.milestones and not self.has_announced_fallback:
            self.has_announced_fallback = True
            self.message.setText(self.tr("The graphics card did not answer the check. Installing the AI engine for "
                                         "the processor instead."))
        self._show_detail(job)

    def _tick(self) -> None:
        """Once a second, so the elapsed time of a step that sends nothing keeps running."""
        if self.job is not None and self.job.is_active:
            self._show_detail(self.job)

    def _show_detail(self, job: Job) -> None:
        """What the job is doing now, in up to 3 lines: the step, its figures and what it is doing or working on."""
        step = job.current_step
        if step is None or not job.is_active:
            self.detail.hide()
            self.step_track.set_state(None)
            return
        self.step_track.set_state(step.fraction)
        self.detail.setText(self.detail_text(step, job.remaining(self.queue.clock())))
        self.detail.show()

    def detail_text(self, step: StepProgress, job_remaining: float | None) -> str:
        """'Download the AI engine' over 'Downloading 1.2 of 3.3 GB  ·  4.8 MB/s  ·  7:17 left' (or 'Package 3 of 12
        ·  0:42 elapsed'), then what it is doing now: the phase it announced or what it works on."""
        now = self.queue.clock()
        remaining = job_remaining if job_remaining is not None else step.remaining_at(now)
        if step.unit == "bytes" and step.done is not None:
            figures = [format_download_progress(step.done, step.total, step.rate), format_remaining(remaining)]
        else:
            figures = [format_progress_detail(step.done, step.total, step.unit, None, True),
                       self.elapsed_text(step.duration(now))]
        lines = (step_label(step.id), "  ·  ".join(part for part in figures if part), self.doing_text(step))
        return "\n".join(line for line in lines if line)

    def elapsed_text(self, seconds: float | None) -> str:
        return "" if seconds is None else self.tr("{time} elapsed").format(time=format_clock(seconds))

    def doing_text(self, step: StepProgress) -> str:
        """The phase the step announced, in plain words, or what it works on: files in flight, packages, a module."""
        return describe_phase(step.phase) or self.file_in_flight_text(step)

    def file_in_flight_text(self, step: StepProgress) -> str:
        """The largest file the download step has in flight and how many more: 'torch.whl and 2 more'; the packages an
        update installs the same way; the module the check imports now."""
        kind, items = step.subject.get("kind"), step.subject.get("items", [])
        if kind == engine_setup.MODULES_SUBJECT:
            return self.tr("Loading {module}").format(module=items[0]) if items else ""
        names = engine_setup.subject_file_names(items) if kind == engine_setup.DOWNLOADS_SUBJECT else (
            items if kind == engine_setup.PACKAGES_SUBJECT else [])
        if not names:
            return ""
        if len(names) == 1:
            return names[0]
        return self.tr("{name} and %n more", "", len(names) - 1).format(name=names[0])

    def _on_job_finished(self, job: Job) -> None:
        if job is not self.job:
            return
        self.detail.hide()
        self.elapsed_timer.stop()
        self.step_track.hide()
        if job.status == JobStatus.DONE:
            self.progress.setValue(PROGRESS_STEPS)
            engine_environment.activate()
            state = self.state_reader() or {}
            failed = self.failed_download_names(state)
            fallback_reason = state.get("fallback_reason", "")
            if self.plan and self.plan.get("is_update") and state.get("variant") == self.plan.get("variant"):
                fallback_reason = ""  # the install already told about the card; only a fall back of this run counts
            if not fallback_reason and not failed and not self.slow_notice.isVisibleTo(self):
                self.accept()
                return
            self.message.setText(self.tr("The AI engine is ready."))
            if fallback_reason and self.fallback is None:
                self.fallback = (fallback_reason, state.get("gpu_name", ""))
                self._show_slow_notice()
            self._show_failed_downloads(state.get("failed_downloads", []))
            self._show_final_buttons()
        elif job.status == JobStatus.FAILED:
            self.message.setText(self.tr("The AI engine could not be installed: {error}").format(
                error=error_text(job.error)))
            if job.log_file is not None:
                self._show_notice(self.tr("The log of this attempt is saved in {path}").format(
                    path=str(job.log_file.path)))
            self._show_final_buttons(can_retry=True)

    @staticmethod
    def failed_download_names(state: dict) -> list[str]:
        """The optional downloads that failed, as the person knows them: the program, the language or the sound pack."""
        names = []
        for failure in state.get("failed_downloads", []):
            if failure.get("kind") == first_start_downloads.ADDON:
                names.append(addons.DISPLAY_NAMES.get(failure["name"], failure["name"]))
            elif failure.get("kind") == first_start_downloads.SOUND:
                names.append(pack_name(failure["name"]))
            else:
                names.append(i18n.language_name(failure["name"]))
        return names

    def _show_failed_downloads(self, failures: Sequence[dict]) -> None:
        """Names what could not be downloaded: the engine's add-ons and languages are tried again by the next start,
        the sound packs are downloaded again from Settings."""
        retried = self.failed_download_names({"failed_downloads": [
            failure for failure in failures if failure.get("kind") != first_start_downloads.SOUND]})
        sounds = self.failed_download_names({"failed_downloads": [
            failure for failure in failures if failure.get("kind") == first_start_downloads.SOUND]})
        notices = []
        if retried:
            notices.append(self.tr("These could not be downloaded and will be tried again the next time "
                                   "Zapada Studio starts: {names}.").format(names=", ".join(retried)))
        if sounds:
            notices.append(self.tr("These instrument sounds could not be downloaded; you can download them again "
                                   "from Settings: {names}.").format(names=", ".join(sounds)))
        if notices:
            self._show_notice("\n".join(notices))

    def _show_slow_notice(self) -> None:
        """Says once that everything will be slow on the processor and offers the fast quality right there (unless it
        is already the chosen one), after why the card is not used when there is a reason. It counts as the notice
        the main window would otherwise show."""
        self.slow_notice.setText(self.fast_quality_text() if self.is_fast_quality_set else self.slow_notice_text())
        self.slow_notice.show()
        if self.settings is None:
            return
        self.settings.is_no_gpu_notice_seen = True
        self.fast_button.setVisible(self.settings.separation_quality != engine_options.FAST)

    def use_fast_quality(self) -> None:
        if self.settings is not None:
            self.settings.separation_quality = engine_options.FAST
            self.settings.store.sync()
        self.is_fast_quality_set = True
        self.fast_button.hide()
        self.slow_notice.setText(self.fast_quality_text())

    def _show_notice(self, text: str) -> None:
        self.notice.setText(text)
        self.notice.show()

    def _show_final_buttons(self, can_retry: bool = False) -> None:
        self.later_button.hide()
        self.hide_button.hide()
        self.retry_button.setVisible(can_retry)
        self.close_button.show()
        self.close_button.setDefault(True)
        if self.progress.maximum() == 0:
            self.progress.setRange(0, PROGRESS_STEPS)
            self.progress.setValue(0)

    def closeEvent(self, event) -> None:
        """Closing the window with its title bar keeps the download going in the Jobs panel, like "Hide"."""
        self.plan_task.cancel()
        super().closeEvent(event)

