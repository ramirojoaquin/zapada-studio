"""The Settings dialog: edits the global preferences of `AppSettings`, previews the theme and the palette live, and
calibrates the input latency."""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QT_TRANSLATE_NOOP, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from zapada.app.dialogs.sound_packs_section import SoundPacksSection
from zapada.app.dialogs.tap_calibration_dialog import TapCalibrationDialog
from zapada.app.i18n import SYSTEM_LANGUAGE, available_languages
from zapada.app.library.library_folder import ask_library_folder
from zapada.app.settings import (
    FULLSCREEN_KEYBOARD_CHOICES,
    FULLSCREEN_KEYBOARD_LABELS,
    SOURCE_CHOICES,
    AppSettings,
    settings_label,
)
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import color_palettes, theme
from zapada.app.ui.data_names import note_source_name
from zapada.app.ui.dialog_runner import run_dialog
from zapada.app.ui.live_text import bind_text, bind_tooltip, relabel_combo
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.workers import LatestTask
from zapada.audio.audio_input import SYSTEM_DEFAULT_DEVICE, AudioInput
from zapada.audio.latency_calibration import calibrate_input_latency
from zapada.errors import CodedError
from zapada.runtime import device, engine_options, locations, resource_budget, updates
from zapada.works.view_state import DEFAULT_LOOKAHEAD_SECONDS, MAX_LOOKAHEAD_SECONDS, MIN_LOOKAHEAD_SECONDS

if TYPE_CHECKING:
    from zapada.app.tasks.sound_packs import SoundPackInstaller

logger = logging.getLogger(__name__)

DEVICE_LABELS = {
    device.AUTO: QT_TRANSLATE_NOOP("Settings", "Automatic (GPU if available)"),
    device.CPU: QT_TRANSLATE_NOOP("Settings", "CPU only"),
}
QUALITY_LABELS = {
    engine_options.FAST: QT_TRANSLATE_NOOP("Settings", "Fast (1 pass)"),
    engine_options.BALANCED: QT_TRANSLATE_NOOP("Settings", "Balanced (2 passes)"),
    engine_options.MAXIMUM: QT_TRANSLATE_NOOP("Settings", "Maximum (the models' own passes)"),
}
PALETTE_LABELS = {
    color_palettes.STANDARD: QT_TRANSLATE_NOOP("Settings", "Standard"),
    color_palettes.COLORBLIND: QT_TRANSLATE_NOOP("Settings", "Colorblind (Okabe-Ito)"),
}
THEME_LABELS = {
    theme.SYSTEM: QT_TRANSLATE_NOOP("Settings", "Follow the system"),
    theme.DARK: QT_TRANSLATE_NOOP("Settings", "Dark"),
    theme.LIGHT: QT_TRANSLATE_NOOP("Settings", "Light"),
}
PARALLEL_LABELS = {
    resource_budget.AUTOMATIC: QT_TRANSLATE_NOOP("Settings", "Automatic (based on the machine)"),
    resource_budget.MANUAL: QT_TRANSLATE_NOOP("Settings", "Manual"),
}
UPDATE_MODE_LABELS = {
    updates.AUTOMATIC: QT_TRANSLATE_NOOP("Settings", "Automatic"),
    updates.NOTIFY: QT_TRANSLATE_NOOP("Settings", "Notify only"),
    updates.OFF: QT_TRANSLATE_NOOP("Settings", "Off"),
}
AUTOMATIC_SOURCE = "auto"


def translated_by(labels: dict[str, str]) -> Callable[[str], str]:
    """The label function of a combo whose codes map to marked texts of the "Settings" context."""
    return lambda code: settings_label(labels[code])


def source_label(code: str) -> str:
    """The label of a default notes source: the shared source names plus the automatic choice."""
    if code == AUTOMATIC_SOURCE:
        return settings_label(QT_TRANSLATE_NOOP("Settings", "Best available"))
    return note_source_name(code)


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent: QWidget | None = None,
                 audio_input: AudioInput | None = None,
                 sound_packs: SoundPackInstaller | None = None) -> None:
        super().__init__(parent)
        self.sound_packs_section = None if sound_packs is None else SoundPacksSection(sound_packs)
        self.settings = settings
        self.audio_input = audio_input
        self.input_latency_ms = settings.input_latency_ms
        self._initial_input_device = audio_input.device_name if audio_input is not None else SYSTEM_DEFAULT_DEVICE
        self.setWindowTitle(self.tr("Settings"))
        self.setMinimumWidth(640)
        self.language_combo = QComboBox()
        self.language_combo.addItem(self.tr("System"), SYSTEM_LANGUAGE)
        for code, name in available_languages():
            self.language_combo.addItem(name, code)
        self.language_combo.setCurrentIndex(self.language_combo.findData(settings.language))
        self._build_theme_controls()
        self._build_palette_controls()
        self.source_combo = self._choice_combo(SOURCE_CHOICES, source_label, settings.default_source)
        self.lookahead_spin = QDoubleSpinBox()
        self.lookahead_spin.setRange(MIN_LOOKAHEAD_SECONDS, MAX_LOOKAHEAD_SECONDS)
        self.lookahead_spin.setSingleStep(0.5)
        self.lookahead_spin.setDecimals(1)
        self.lookahead_spin.setSuffix(" s")
        self.lookahead_spin.setValue(settings.default_lookahead)
        enable_reset_on_right_click(
            self.lookahead_spin, lambda: self.lookahead_spin.setValue(DEFAULT_LOOKAHEAD_SECONDS),
            f"{DEFAULT_LOOKAHEAD_SECONDS:.1f} s")
        self.fullscreen_combo = self._choice_combo(
            FULLSCREEN_KEYBOARD_CHOICES, translated_by(FULLSCREEN_KEYBOARD_LABELS), settings.fullscreen_keyboard)
        self.device_combo = self._choice_combo(
            device.SETTING_CHOICES, translated_by(DEVICE_LABELS), settings.transcription_device)
        device_label = QLabel()
        bind_text(device_label, lambda: self.tr("Transcription processor"))
        bind_tooltip(device_label, self._device_tooltip)
        bind_tooltip(self.device_combo, self._device_tooltip)
        self._build_parallel_controls()
        self._build_engine_controls()
        self._build_library_controls()
        self.update_mode_combo = self._choice_combo(
            updates.MODES, translated_by(UPDATE_MODE_LABELS),
            settings.update_mode if updates.is_update_check_allowed() else updates.OFF)
        self.update_mode_combo.setEnabled(updates.is_update_check_allowed())
        bind_tooltip(self.update_mode_combo, self._update_check_tooltip)
        self.status_label = QLabel()
        self.status_label.setObjectName("Caption")
        self.status_label.setWordWrap(True)
        self._build_audio_input_controls()
        title = QLabel(self.tr("Settings"))
        title.setObjectName("Title")
        groups = QVBoxLayout()
        groups.setSpacing(theme.SPACE_3)
        groups.addWidget(self._section_title(self.tr("GENERAL")))
        groups.addLayout(self._form_of((
            (self.tr("Language"), self.language_combo), (self.tr("Theme"), self.theme_combo),
            (self.tr("Colors"), self.palette_combo), (self.tr("Updates"), self.update_mode_combo))))
        groups.addWidget(self._section_title(self.tr("LIBRARY")))
        groups.addLayout(self._form_of((
            (self.tr("Library folder"), self.library_row), ("", self.library_caption))))
        groups.addWidget(self._section_title(self.tr("NOTES AND VIEW")))
        groups.addLayout(self._form_of((
            (self.tr("Default notes source"), self.source_combo),
            (self.tr("Falling notes lookahead"), self.lookahead_spin),
            (self.tr("Keyboard in fullscreen"), self.fullscreen_combo))))
        groups.addWidget(self._section_title(self.tr("TRANSCRIPTION AND JOBS")))
        groups.addLayout(self._form_of((
            (device_label, self.device_combo), (self.quality_label, self.quality_combo),
            (self.threads_label, self.threads_spin), (self.parallel_label, self.parallel_combo),
            (self.manual_gpu_label, self.manual_gpu_spin), (self.manual_cpu_label, self.manual_cpu_spin))))
        if self.sound_packs_section is not None:
            groups.addWidget(self._section_title(self.tr("INSTRUMENT SOUNDS")))
            groups.addWidget(self.sound_packs_section)
        if self.audio_input is not None:
            groups.addWidget(self._section_title(self.tr("MICROPHONE AND LATENCY")))
            groups.addLayout(self._form_of((
                (self.tr("Microphone (input)"), self.input_device_combo),
                (self.tr("Input latency"), self.latency_row))))
        hint = QLabel(self.tr("Lookahead is how many seconds of upcoming notes the falling view shows. "
                              "Each work remembers its own once you change it."))
        hint.setObjectName("Caption")
        hint.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, theme.SPACE_3, 0)
        content_layout.setSpacing(theme.SPACE_4)
        content_layout.addWidget(title)
        content_layout.addLayout(groups)
        content_layout.addWidget(self.status_label)
        content_layout.addWidget(hint)
        content_layout.addStretch(1)
        # On a short screen the content scrolls instead of squeezing the controls until their text is cut off.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_4)
        layout.addWidget(scroll, 1)
        layout.addWidget(buttons)
        screen = self.screen()
        available_height = screen.availableGeometry().height() if screen is not None else 800
        wanted_height = content.sizeHint().height() + buttons.sizeHint().height() + theme.SPACE_5 * 2 + theme.SPACE_4
        self.resize(max(self.sizeHint().width(), self.minimumWidth()), min(wanted_height, int(available_height * 0.9)))

    def _choice_combo(self, codes: Iterable[str], label_for: Callable[[str], str], current: str) -> QComboBox:
        """A combo with one item per code, labelled in the interface language and relabelled when it changes."""
        combo = QComboBox()
        for code in codes:
            combo.addItem("", code)
        combo.setCurrentIndex(combo.findData(current))
        relabel_combo(self, combo, label_for)
        return combo

    @staticmethod
    def _section_title(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SectionTitle")
        return label

    @staticmethod
    def _form_of(rows) -> QFormLayout:
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for label, field in rows:
            form.addRow(label, field)
        return form

    def _build_theme_controls(self) -> None:
        """Theme: follow the system, dark or light. It changes live when chosen, without restarting; Cancel restores
        the previous one; right click goes back to Follow the system."""
        self._initial_theme = theme.theme_choice()
        self.theme_combo = self._choice_combo(theme.THEME_CHOICES, translated_by(THEME_LABELS), self._initial_theme)
        bind_tooltip(self.theme_combo, lambda: self.tr("Light or dark interface. Follow the system changes along with "
                                                       "the light or dark mode of the operating system."))
        self.theme_combo.currentIndexChanged.connect(self._preview_theme)
        enable_reset_on_right_click(
            self.theme_combo, lambda: self.theme_combo.setCurrentIndex(self.theme_combo.findData(theme.SYSTEM)),
            lambda: settings_label(THEME_LABELS[theme.SYSTEM]))

    def _preview_theme(self) -> None:
        theme.apply_theme(self.theme_combo.currentData())

    def _build_palette_controls(self) -> None:
        """Data colors: Standard or Color-blind (Okabe-Ito). It changes live when chosen, without restarting; Cancel
        restores the previous palette; right click goes back to Standard."""
        self._initial_palette = theme.active_palette()
        self.palette_combo = self._choice_combo(
            color_palettes.PALETTE_NAMES, translated_by(PALETTE_LABELS), self._initial_palette)
        bind_tooltip(self.palette_combo, lambda: self.tr("Colors of the hands, tracks and instruments. The colorblind "
                                                         "palette (Okabe-Ito) stays distinguishable with protanopia, "
                                                         "deuteranopia and tritanopia."))
        self.palette_combo.currentIndexChanged.connect(self._preview_palette)
        enable_reset_on_right_click(
            self.palette_combo, lambda: self.palette_combo.setCurrentIndex(
                self.palette_combo.findData(color_palettes.STANDARD)),
            lambda: settings_label(PALETTE_LABELS[color_palettes.STANDARD]))

    def _preview_palette(self) -> None:
        theme.apply_palette(self.palette_combo.currentData())

    def reject(self) -> None:
        """Cancel leaves the theme, the palette and the live microphone as they were when the dialog opened."""
        if theme.theme_choice() != self._initial_theme:
            theme.apply_theme(self._initial_theme)
        if theme.active_palette() != self._initial_palette:
            theme.apply_palette(self._initial_palette)
        self._restore_input_device()
        super().reject()

    def _restore_input_device(self) -> None:
        if self.audio_input is None or self.audio_input.device_name == self._initial_input_device:
            return
        try:
            self.audio_input.select_device(self._initial_input_device)
        except CodedError as error:
            logger.warning("Could not go back to the microphone %r: %s", self._initial_input_device, error)

    def _build_library_controls(self) -> None:
        """The library folder: where projects and quick works go. It is chosen with a folder picker; right click goes
        back to the default. If ZAPADA_LIBRARY_DIR is set, the picker is disabled."""
        self.library_folder = locations.library_dir()
        self._saved_library_folder = self.library_folder
        self.has_library_changed = False
        self.library_edit = QLineEdit(str(self.library_folder))
        self.library_edit.setReadOnly(True)
        self.library_button = QPushButton(self.tr("Choose..."))
        self.library_button.clicked.connect(self.choose_library_folder)
        self.library_row = QWidget()
        row = QHBoxLayout(self.library_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.library_edit, 1)
        row.addWidget(self.library_button)
        self.library_caption = QLabel()
        self.library_caption.setObjectName("Caption")
        self.library_caption.setWordWrap(True)
        if locations.is_library_fixed_by_variable():
            self.library_row.setEnabled(False)
            self.library_row.setToolTip(self.tr("Set by the ZAPADA_LIBRARY_DIR environment variable."))
        self._show_library_caption()
        enable_reset_on_right_click(self.library_row, self.reset_library_folder,
                                    lambda: str(locations.default_library_dir()))

    def _show_library_caption(self) -> None:
        """Where projects and quick works end up: the real folders, not a fixed name."""
        if self.library_folder == self._saved_library_folder:
            projects, quick = locations.projects_dir(), locations.quick_dir()
        else:
            projects = self.library_folder / locations.PROJECTS_FOLDER_NAME
            quick = self.library_folder / locations.QUICK_FOLDER_NAME
        self.library_caption.setText(self.tr("Projects: {projects}\nQuick works: {quick}\n"
                                             "Existing works are not moved.")
                                     .format(projects=projects, quick=quick))

    def choose_library_folder(self) -> None:
        folder = ask_library_folder(self)
        if folder is not None:
            self._set_library_folder(folder)

    def reset_library_folder(self) -> None:
        self._set_library_folder(locations.default_library_dir())

    def _set_library_folder(self, folder: Path) -> None:
        self.library_folder = folder
        self.library_edit.setText(str(folder))
        self._show_library_caption()

    def _build_audio_input_controls(self) -> None:
        """Microphone for the tuner and My voice, and the calibration of its latency (clicks through the
        speakers that come back through the microphone)."""
        self.input_device_combo = QComboBox()
        self.latency_label = QLabel()
        self.calibrate_button = QPushButton(self.tr("Calibrate"))
        self.calibrate_button.clicked.connect(self.calibrate_latency)
        self.latency_row = QWidget()
        row_layout = QHBoxLayout(self.latency_row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(self.latency_label, 1)
        row_layout.addWidget(self.calibrate_button)
        self.tap_calibrate_button = QPushButton(self.tr("Calibrate by tapping..."))
        self.tap_calibrate_button.setToolTip(self.tr("Tap along with a regular click, with a key or "
                                                     "the microphone, and use the median offset."))
        self.tap_calibrate_button.clicked.connect(self.calibrate_latency_by_tapping)
        row_layout.addWidget(self.tap_calibrate_button)
        self._calibration = LatestTask("calibrate the input latency", self)
        self._calibration.finished.connect(self._show_calibration_result)
        self._calibration.failed.connect(self._show_calibration_failure)
        enable_reset_on_right_click(self.latency_row, self._reset_latency, self.tr("not calibrated"))
        self._show_latency()
        if self.audio_input is None:
            return
        saved = self.settings.input_device
        self.input_device_combo.addItem(self.tr("System default"), SYSTEM_DEFAULT_DEVICE)
        try:
            names = list(dict.fromkeys(entry.name for entry in self.audio_input.list_devices()))
        except CodedError as error:
            names = []
            self.status_label.setText(error_text(error.info))
        for name in names:
            self.input_device_combo.addItem(name, name)
        if saved and saved not in names:
            self.input_device_combo.addItem(self.tr("{device} (not connected)").format(device=saved), saved)
        self.input_device_combo.setCurrentIndex(max(0, self.input_device_combo.findData(saved)))
        self.input_device_combo.setToolTip(self.tr("The microphone the tuner listens to."))
        self.calibrate_button.setToolTip(self.tr("Plays a few clicks through the speakers and measures how long they "
                                                 "take to come back through the microphone."))

    def _show_latency(self) -> None:
        if self.input_latency_ms > 0:
            self.latency_label.setText(self.tr("{ms} ms").format(ms=f"{self.input_latency_ms:.1f}"))
        else:
            self.latency_label.setText(self.tr("Not calibrated"))

    def _reset_latency(self) -> None:
        self.input_latency_ms = 0.0
        self._show_latency()

    def calibrate_latency(self) -> None:
        """Measures in the background with the microphone chosen now (not saved yet): it takes about 4 seconds."""
        if self.audio_input is None or self._calibration.is_running:
            return
        if not self._select_input_device_for_calibration():
            return
        self.calibrate_button.setEnabled(False)
        self.latency_label.setText(self.tr("Measuring..."))
        self._calibration.start(self._measure_latency, self.audio_input)

    def calibrate_latency_by_tapping(self) -> None:
        """Opens the manual calibration; if the user takes the value, it becomes the input latency and is saved right
        away, without going through Save."""
        if not self._select_input_device_for_calibration():
            return
        dialog = TapCalibrationDialog(self.audio_input, parent=self)
        if run_dialog(dialog) and dialog.latency_ms is not None:
            self.input_latency_ms = dialog.latency_ms
            self.settings.input_latency_ms = dialog.latency_ms
            self.status_label.clear()
            self._show_latency()

    def _select_input_device_for_calibration(self) -> bool:
        """Points the app's live input at the microphone chosen here; false (with the reason shown) when it cannot."""
        if self.audio_input is None:
            return True
        try:
            self.audio_input.select_device(self.input_device_combo.currentData())
        except CodedError as error:
            self.status_label.setText(error_text(error.info))
            return False
        return True

    @staticmethod
    def _measure_latency(audio_input: AudioInput) -> tuple[float, str]:
        """The latency in ms and the failure text (empty if it measured); runs in the background thread."""
        try:
            return calibrate_input_latency(audio_input), ""
        except CodedError as error:
            return 0.0, error_text(error.info)

    def _show_calibration_result(self, outcome: tuple[float, str]) -> None:
        latency_ms, failure = outcome
        if failure:
            self._show_calibration_failure(failure)
            return
        self.input_latency_ms = float(latency_ms)
        self.status_label.clear()
        self.calibrate_button.setEnabled(True)
        self._show_latency()

    def _show_calibration_failure(self, message: str) -> None:
        self.calibrate_button.setEnabled(True)
        self._show_latency()
        self.status_label.setText(message)

    def _build_parallel_controls(self) -> None:
        """Parallel jobs: automatic (default) or manual with GPU and CPU slots. The slots only apply in manual; right
        click resets each control to its default."""
        self.parallel_combo = self._choice_combo(
            resource_budget.PARALLEL_MODES, translated_by(PARALLEL_LABELS), self.settings.parallel_mode)
        self.parallel_label = QLabel()
        bind_text(self.parallel_label, lambda: self.tr("Parallel jobs"))
        for widget in (self.parallel_label, self.parallel_combo):
            bind_tooltip(widget, self._parallel_tooltip)
        enable_reset_on_right_click(
            self.parallel_combo, lambda: self.parallel_combo.setCurrentIndex(
                self.parallel_combo.findData(resource_budget.AUTOMATIC)),
            lambda: settings_label(PARALLEL_LABELS[resource_budget.AUTOMATIC]))
        self.manual_gpu_spin = self._manual_jobs_spin(
            self.settings.manual_gpu_jobs, resource_budget.MAX_MANUAL_GPU_JOBS, resource_budget.DEFAULT_MANUAL_GPU_JOBS)
        self.manual_cpu_spin = self._manual_jobs_spin(
            self.settings.manual_cpu_jobs, resource_budget.MAX_MANUAL_CPU_JOBS, resource_budget.DEFAULT_MANUAL_CPU_JOBS)
        self.manual_gpu_label = QLabel()
        bind_text(self.manual_gpu_label, lambda: self.tr("AI jobs at once (manual)"))
        self.manual_cpu_label = QLabel()
        bind_text(self.manual_cpu_label, lambda: self.tr("CPU jobs at once (manual)"))
        self.parallel_combo.currentIndexChanged.connect(self._sync_manual_enabled)
        self._sync_manual_enabled()

    def _build_engine_controls(self) -> None:
        """Separation quality (the overlap passes of the separation models) and the limit of CPU threads the engines
        may use (0 shows "All"). Right click resets each control."""
        default_quality = self.settings.default_separation_quality
        self.quality_combo = self._choice_combo(
            engine_options.QUALITY_CHOICES, translated_by(QUALITY_LABELS), self.settings.separation_quality)
        self.quality_label = QLabel()
        bind_text(self.quality_label, lambda: self.tr("Separation quality"))
        for widget in (self.quality_label, self.quality_combo):
            bind_tooltip(widget, self._quality_tooltip)
        enable_reset_on_right_click(
            self.quality_combo,
            lambda: self.quality_combo.setCurrentIndex(self.quality_combo.findData(default_quality)),
            lambda: settings_label(QUALITY_LABELS[default_quality]))
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(0, len(device.available_cpus()))
        self.threads_spin.setSpecialValueText(self.tr("All"))
        self.threads_spin.setValue(self.settings.cpu_thread_limit)
        self.threads_label = QLabel()
        bind_text(self.threads_label, lambda: self.tr("CPU threads for the engines"))
        for widget in (self.threads_label, self.threads_spin):
            bind_tooltip(widget, self._threads_tooltip)
        enable_reset_on_right_click(self.threads_spin, lambda: self.threads_spin.setValue(0), lambda: self.tr("All"))

    def _quality_tooltip(self) -> str:
        return self.tr("How many passes the separation models make over the audio. Maximum is the most careful and the "
                       "slowest; Fast makes a single pass, which on a computer without a graphics card is several "
                       "times quicker. Every work is separated in full in any case. Maximum is the default with a "
                       "graphics card and Fast without one.")

    def _threads_tooltip(self) -> str:
        return self.tr("The most processor threads the engines may use, so the computer stays usable while they work. "
                       "All lets each engine pick what suits this machine.")

    @staticmethod
    def _manual_jobs_spin(value: int, maximum: int, default: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(1, maximum)
        spin.setValue(value)
        enable_reset_on_right_click(spin, lambda: spin.setValue(default), str(default))
        return spin

    def _sync_manual_enabled(self) -> None:
        is_manual = self.parallel_combo.currentData() == resource_budget.MANUAL
        for widget in (self.manual_gpu_spin, self.manual_cpu_spin, self.manual_gpu_label, self.manual_cpu_label):
            widget.setEnabled(is_manual)

    def _parallel_tooltip(self) -> str:
        return self.tr("Automatic starts more jobs at once while the free GPU memory, RAM and cores of this machine "
                       "allow it, leaving alone what other programs use. Manual uses the fixed numbers below.")

    def _update_check_tooltip(self) -> str:
        if not updates.is_update_check_allowed():
            return self.tr("Turned off for this installation by the ZAPADA_NO_UPDATE_CHECK variable")
        return self.tr("Once a day the installed app asks the project's GitHub page for the latest release. Automatic "
                       "downloads it in the background and installs it when you restart or quit; Notify only just "
                       "tells you; Off never asks. Nothing about you or your works is sent.")

    def _device_tooltip(self) -> str:
        return self.tr("Transcription, beat tracking, separation and lyrics use the GPU when there is one "
                       "(NVIDIA, AMD, Intel or Apple). CPU only is slower but works on any computer.")

    def save(self) -> bool:
        """Saves the choices; returns True if the language changed (the window applies it at once)."""
        language = self.language_combo.currentData()
        has_language_changed = language != self.settings.language
        self.settings.language = language
        self.settings.color_palette = self.palette_combo.currentData()
        self.settings.theme = self.theme_combo.currentData()
        self.settings.default_source = self.source_combo.currentData()
        self.settings.default_lookahead = self.lookahead_spin.value()
        self.settings.fullscreen_keyboard = self.fullscreen_combo.currentData()
        self.settings.transcription_device = self.device_combo.currentData()
        self.settings.separation_quality = self.quality_combo.currentData()
        self.settings.cpu_thread_limit = self.threads_spin.value()
        self.settings.parallel_mode = self.parallel_combo.currentData()
        self.settings.manual_gpu_jobs = self.manual_gpu_spin.value()
        self.settings.manual_cpu_jobs = self.manual_cpu_spin.value()
        if self.update_mode_combo.isEnabled():
            self.settings.update_mode = self.update_mode_combo.currentData()
        if self.audio_input is not None:
            self.settings.input_device = self.input_device_combo.currentData()
            self.settings.input_latency_ms = self.input_latency_ms
        self.settings.store.sync()
        self._save_library_folder()
        return has_language_changed

    def _save_library_folder(self) -> None:
        """Writes the chosen folder to config.toml; works that already exist stay where they are."""
        if self.library_folder == self._saved_library_folder or not self.library_row.isEnabled():
            return
        is_default = self.library_folder == locations.default_library_dir()
        locations.set_library_dir(None if is_default else self.library_folder)
        self.has_library_changed = True
