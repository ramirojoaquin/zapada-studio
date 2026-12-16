"""The Settings dialog: edits the global preferences of `AppSettings`, previews the theme and the palette live, applies
the audio output live and calibrates the input latency."""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QT_TRANSLATE_NOOP, Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from zapada.app.dialogs.sound_packs_section import SoundPacksSection
from zapada.app.dialogs.tap_calibration_dialog import TapCalibrationDialog
from zapada.app.dialogs.update_panel import UpdatePanel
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
from zapada.app.ui.bar_layout import BAR_LAYOUTS
from zapada.app.ui.controls import SegmentedControl, ToggleSwitch
from zapada.app.ui.data_names import note_source_name
from zapada.app.ui.dialog_runner import run_dialog
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, relabel_combo
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.workers import LatestTask
from zapada.app.ui.zone_bar import bar_layout_label
from zapada.app.viewers.approach_cues import (
    CUE_MODES,
    CUE_STEPS_PER_SECOND,
    DEFAULT_CUE_SECONDS,
    MAX_CUE_SECONDS,
    MIN_CUE_SECONDS,
)
from zapada.app.work.stage_bars import CUE_LABELS
from zapada.audio.audio_input import SYSTEM_DEFAULT_DEVICE, AudioInput
from zapada.audio.latency_calibration import calibrate_input_latency
from zapada.audio.output_devices import (
    AUTOMATIC_BUFFER,
    BUFFER_CHOICES,
    SYSTEM_DEFAULT,
    OutputSettings,
    buffer_milliseconds,
    list_host_apis,
    list_output_devices,
)
from zapada.errors import CodedError, ErrorInfo
from zapada.runtime import device, engine_options, locations, resource_budget, updates
from zapada.separation import grouping
from zapada.works.view_state import DEFAULT_LOOKAHEAD_SECONDS, MAX_LOOKAHEAD_SECONDS, MIN_LOOKAHEAD_SECONDS

if TYPE_CHECKING:
    from zapada.app.player.track_mixer import TrackMixer
    from zapada.app.tasks.sound_packs import SoundPackInstaller
    from zapada.app.update_controller import UpdateController

logger = logging.getLogger(__name__)

DEVICE_LABELS = {
    device.AUTO: QT_TRANSLATE_NOOP("Settings", "Automatic (GPU if available)"),
    device.CPU: QT_TRANSLATE_NOOP("Settings", "CPU only"),
}
QUALITY_LABELS = {
    engine_options.FAST: QT_TRANSLATE_NOOP("Settings", "Fast"),
    engine_options.BALANCED: QT_TRANSLATE_NOOP("Settings", "Balanced"),
    engine_options.MAXIMUM: QT_TRANSLATE_NOOP("Settings", "Maximum"),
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
SPLIT_MODE_LABELS = {
    grouping.SPLIT_AUTOMATICALLY: QT_TRANSLATE_NOOP("Settings", "Split automatically"),
    grouping.ASK_ONCE: QT_TRANSLATE_NOOP("Settings", "Ask once per work"),
    grouping.KEEP_TOGETHER: QT_TRANSLATE_NOOP("Settings", "Keep together"),
}
AUTOMATIC_SOURCE = "auto"
LOOKAHEAD_STEPS_PER_SECOND = 10
VALUE_LABEL_WIDTH = 56
SLIDER_MINIMUM_WIDTH = 140
# The dialog never asks for more width than this, so it also fits a small screen.
PREFERRED_WIDTH = 640
SCREEN_MARGIN = 40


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
                 sound_packs: SoundPackInstaller | None = None,
                 updater: UpdateController | None = None, audio_output: TrackMixer | None = None) -> None:
        super().__init__(parent)
        self.sound_packs_section = None if sound_packs is None else SoundPacksSection(sound_packs)
        self.settings = settings
        self.audio_input = audio_input
        self.audio_output = audio_output
        self.input_latency_ms = settings.input_latency_ms
        self._initial_input_device = audio_input.device_name if audio_input is not None else SYSTEM_DEFAULT_DEVICE
        self.setWindowTitle(self.tr("Settings"))
        screen = self.screen()
        available = screen.availableGeometry() if screen is not None else None
        self._available_width = available.width() if available is not None else 1280
        self.setMinimumWidth(min(PREFERRED_WIDTH, self._available_width - SCREEN_MARGIN))
        self.language_combo = QComboBox()
        self.language_combo.addItem(self.tr("System"), SYSTEM_LANGUAGE)
        for code, name in available_languages():
            self.language_combo.addItem(name, code)
        self.language_combo.setCurrentIndex(self.language_combo.findData(settings.language))
        self._build_theme_controls()
        self._build_palette_controls()
        self._build_high_contrast_controls()
        self.source_combo = self._choice_combo(SOURCE_CHOICES, source_label, settings.default_source)
        self._build_lookahead_controls()
        self._build_anticipation_controls()
        self.bar_layout_combo = self._choice_combo([layout.value for layout in BAR_LAYOUTS], bar_layout_label,
                                                   settings.bar_layout.value)
        self.anticipation_choice = self._segmented([mode.value for mode in CUE_MODES],
                                                   lambda code: CUE_LABELS[code](), settings.anticipation)
        self.fullscreen_choice = self._segmented(
            FULLSCREEN_KEYBOARD_CHOICES, translated_by(FULLSCREEN_KEYBOARD_LABELS), settings.fullscreen_keyboard)
        self.device_choice = self._segmented(
            device.SETTING_CHOICES, translated_by(DEVICE_LABELS), settings.transcription_device)
        device_label = QLabel()
        bind_text(device_label, lambda: self.tr("Transcription processor"))
        bind_tooltip(device_label, self._device_tooltip)
        bind_tooltip(self.device_choice, self._device_tooltip)
        self._build_parallel_controls()
        self._build_grouping_controls()
        self._build_engine_controls()
        self._build_others_separation_controls()
        self._build_library_controls()
        self._build_update_controls(updater)
        self.status_label = QLabel()
        self.status_label.setObjectName("Caption")
        self.status_label.setWordWrap(True)
        self._build_audio_input_controls()
        self._build_audio_output_controls()
        title = QLabel(self.tr("Settings"))
        title.setObjectName("Title")
        groups = QVBoxLayout()
        groups.setSpacing(theme.SPACE_3)
        groups.addWidget(self._section_title(self.tr("GENERAL")))
        groups.addLayout(self._form_of((
            (self.tr("Language"), self._field(self.language_combo, lambda: self.tr(
                "The language of the menus and messages. System follows your computer."))),
            (self.tr("Theme"), self._field(self.theme_choice, lambda: self.tr(
                "Light or dark look. Follow the system switches along with your computer."))),
            (self.tr("Colors"), self._field(self.palette_choice, lambda: self.tr(
                "The colors of the hands, tracks and instruments. Colorblind keeps them easy to tell apart."))),
            (self.tr("High contrast"), self._field(self.high_contrast_switch, lambda: self.tr(
                "Stronger text, lines and focus outlines for low vision. It works with any colors."))),
            (self.tr("Updates"), self.update_box))))
        groups.addWidget(self._section_title(self.tr("LIBRARY")))
        groups.addLayout(self._form_of((
            (self.tr("Library folder"), self.library_row), ("", self.library_caption))))
        groups.addWidget(self._section_title(self.tr("NOTES AND VIEW")))
        groups.addLayout(self._form_of((
            (self.tr("Default notes source"), self._field(self.source_combo, lambda: self.tr(
                "Which notes the viewers show first when a work has several versions."))),
            (self.tr("Falling notes lookahead"), self._field(self.lookahead_row, lambda: self.tr(
                "How many seconds of upcoming notes the falling view shows. "
                "Each work remembers its own once you change it."))),
            (self.tr("Keyboard in fullscreen"), self._field(self.fullscreen_choice, lambda: self.tr(
                "Where the piano keyboard goes when the video fills the screen."))),
            (self.tr("Viewer bars"), self._field(self.bar_layout_combo, lambda: self.tr(
                "How the bars of the viewers are laid out. Automatic uses 2 rows on a big viewer, one row of chips on "
                "a medium one and a minimal bar with a settings panel on a small one."))),
            (self.tr("Upcoming"), self._field(self.anticipation_choice, lambda: self.tr(
                "How the drawing of the instrument (keys, drums, strings, fingering) announces the next note: "
                "nothing, fading in, or a ring that closes onto it. Choose No cue to play from memory or by ear."))),
            (self.tr("Upcoming window"), self._field(self.anticipation_row, lambda: self.tr(
                "How many seconds before it sounds the next note is announced. Right click goes back to the "
                "default."))))))
        groups.addWidget(self._section_title(self.tr("TRACKS")))
        groups.addLayout(self._form_of((
            (self.tr("Split a family at"), self._field(self.split_threshold_row, lambda: self.tr(
                "A family (strings, winds, brass...) is shown as its instruments when they explain at least this "
                "much of its sound."))),
            (self.tr("When a family could be split"), self._field(self.split_mode_choice, lambda: self.tr(
                "Split them at once, ask once for each work, or always keep the family as one track. "
                "Join and Split in the mixer work in every case."))))))
        groups.addWidget(self._section_title(self.tr("TRANSCRIPTION AND JOBS")))
        groups.addLayout(self._form_of((
            (device_label, self._field(self.device_choice, lambda: self.tr(
                "Use the graphics card when there is one, or always the processor."))),
            (self.quality_label, self._field(self.quality_choice, lambda: self.tr(
                "More passes separate the instruments more cleanly but take longer: "
                "Fast makes 1, Balanced 2 and Maximum as many as each model does."))),
            (self.others_label, self._field(self.others_switch, lambda: self.tr(
                "Without a graphics card, splitting the background mix into its instruments is the longest step. "
                "Off, each work offers it in its Steps panel when you want it."))),
            (self.threads_label, self._field(self.threads_row, lambda: self.tr(
                "The most processor threads the engines use. All lets each one decide."))),
            (self.parallel_label, self._field(self.parallel_choice, lambda: self.tr(
                "Automatic runs as many jobs at once as this computer can handle. "
                "Manual uses the numbers below."))),
            (self.manual_gpu_label, self._field(self.manual_gpu_row, lambda: self.tr(
                "Heavy jobs (the AI models) that may run at the same time."))),
            (self.manual_cpu_label, self._field(self.manual_cpu_row, lambda: self.tr(
                "Lighter jobs (conversions and analysis) that may run at the same time."))))))
        if self.sound_packs_section is not None:
            groups.addWidget(self._section_title(self.tr("INSTRUMENT SOUNDS")))
            groups.addWidget(self.sound_packs_section)
        self.audio_title = None
        if self.audio_output is not None:
            self.audio_title = self._section_title(self.tr("AUDIO"))
            groups.addWidget(self.audio_title)
            groups.addLayout(self._form_of((
                (self.tr("Driver"), self._field(self.driver_combo, lambda: self.tr(
                    "How the app talks to the sound card. The system default suits almost every computer."))),
                (self.tr("Output device"), self._field(self.output_device_combo, lambda: self.tr(
                    "Where all of the app's sound plays."))),
                (self.tr("Buffer size"), self._field(self.buffer_row, lambda: self.tr(
                    "A larger buffer stops stuttering on a busy computer; a smaller one answers sooner. "
                    "Automatic suits most computers."))))))
        if self.audio_input is not None:
            groups.addWidget(self._section_title(self.tr("MICROPHONE AND LATENCY")))
            groups.addLayout(self._form_of((
                (self.tr("Microphone (input)"), self._field(self.input_device_combo, lambda: self.tr(
                    "The microphone the tuner and My voice listen to."))),
                (self.tr("Input latency"), self._field(self.latency_row, lambda: self.tr(
                    "How long sound takes to come back through the microphone, so what you play lines up."))))))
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
        content_layout.addStretch(1)
        # On a short screen the content scrolls instead of squeezing the controls until their text is cut off.
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(content)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_4)
        layout.addWidget(self._scroll, 1)
        layout.addWidget(buttons)
        available_height = available.height() if available is not None else 800
        wanted_height = content.sizeHint().height() + buttons.sizeHint().height() + theme.SPACE_5 * 2 + theme.SPACE_4
        wanted_width = max(self.sizeHint().width(), self.minimumWidth())
        self.resize(min(wanted_width, self._available_width - SCREEN_MARGIN),
                    min(wanted_height, int(available_height * 0.9)))

    def resizeEvent(self, event: QResizeEvent) -> None:
        """In a narrow dialog the segmented controls that no longer fit become a drop-down menu."""
        super().resizeEvent(event)
        room = self._scroll.viewport().width() - theme.SPACE_3
        for control in self.findChildren(SegmentedControl):
            control.set_dropdown(control.options_width() > room)

    def _field(self, control: QWidget, help_text: Callable[[], str]) -> QWidget:
        """The control with a subtle line under it that says, in plain words, what the setting does."""
        field = QWidget()
        column = QVBoxLayout(field)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(theme.SPACE_1)
        caption = QLabel()
        caption.setObjectName("Caption")
        caption.setWordWrap(True)
        bind_text(caption, help_text)
        column.addWidget(control, 0, Qt.AlignmentFlag.AlignLeft if isinstance(control, SegmentedControl) else
                         Qt.AlignmentFlag(0))
        column.addWidget(caption)
        return field

    def _segmented(self, codes: Iterable[str], label_for: Callable[[str], str], current: str) -> SegmentedControl:
        """A segmented control with one option per code, labelled in the interface language."""
        control = SegmentedControl()
        for code in codes:
            control.add_option(code, lambda code=code: label_for(code))
        control.set_current(current)
        return control

    @staticmethod
    def _slider_row(slider: QSlider, text_for: Callable[[int], str]) -> QWidget:
        """A slider with its value written at the right, in the interface language."""
        slider.setMinimumWidth(SLIDER_MINIMUM_WIDTH)
        value_label = QLabel()
        value_label.setFont(theme.tabular_font(theme.FONT_SIZE_SMALL))
        value_label.setMinimumWidth(VALUE_LABEL_WIDTH)
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        def show_value() -> None:
            value_label.setText(text_for(slider.value()))

        slider.valueChanged.connect(show_value)
        bind_call(value_label, show_value)
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(slider, 1)
        row_layout.addWidget(value_label)
        return row

    def _build_lookahead_controls(self) -> None:
        """Falling notes lookahead: a slider in tenths of a second; right click goes back to the default."""
        self.lookahead_slider = QSlider(Qt.Orientation.Horizontal)
        self.lookahead_slider.setRange(round(MIN_LOOKAHEAD_SECONDS * LOOKAHEAD_STEPS_PER_SECOND),
                                       round(MAX_LOOKAHEAD_SECONDS * LOOKAHEAD_STEPS_PER_SECOND))
        self.lookahead_slider.setSingleStep(LOOKAHEAD_STEPS_PER_SECOND // 2)
        self.lookahead_slider.setPageStep(LOOKAHEAD_STEPS_PER_SECOND)
        self.lookahead_slider.setValue(round(self.settings.default_lookahead * LOOKAHEAD_STEPS_PER_SECOND))
        self.lookahead_row = self._slider_row(
            self.lookahead_slider, lambda steps: f"{steps / LOOKAHEAD_STEPS_PER_SECOND:.1f} s")
        enable_reset_on_right_click(
            self.lookahead_row, lambda: self.lookahead_slider.setValue(
                round(DEFAULT_LOOKAHEAD_SECONDS * LOOKAHEAD_STEPS_PER_SECOND)),
            f"{DEFAULT_LOOKAHEAD_SECONDS:.1f} s")

    def _build_anticipation_controls(self) -> None:
        """The window of the Upcoming cue: a slider in quarters of a second; right click goes back to the default."""
        self.anticipation_slider = QSlider(Qt.Orientation.Horizontal)
        self.anticipation_slider.setRange(round(MIN_CUE_SECONDS * CUE_STEPS_PER_SECOND),
                                          round(MAX_CUE_SECONDS * CUE_STEPS_PER_SECOND))
        self.anticipation_slider.setPageStep(CUE_STEPS_PER_SECOND // 2)
        self.anticipation_slider.setValue(round(self.settings.anticipation_seconds * CUE_STEPS_PER_SECOND))
        self.anticipation_row = self._slider_row(
            self.anticipation_slider, lambda steps: f"{steps / CUE_STEPS_PER_SECOND:.2f} s")
        enable_reset_on_right_click(
            self.anticipation_row, lambda: self.anticipation_slider.setValue(
                round(DEFAULT_CUE_SECONDS * CUE_STEPS_PER_SECOND)), f"{DEFAULT_CUE_SECONDS:.2f} s")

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
        """Label and field side by side; a field too wide for its row drops under its label, and labels wrap."""
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        for label, field in rows:
            if isinstance(label, str):
                label = QLabel(label)
            label.setWordWrap(True)
            form.addRow(label, field)
        return form

    def _build_theme_controls(self) -> None:
        """Theme: follow the system, dark or light. It changes live when chosen, without restarting; Cancel restores
        the previous one; right click goes back to Follow the system."""
        self._initial_theme = theme.theme_choice()
        self.theme_choice = self._segmented(theme.THEME_CHOICES, translated_by(THEME_LABELS), self._initial_theme)
        bind_tooltip(self.theme_choice, lambda: self.tr("Light or dark interface. Follow the system changes along with "
                                                        "the light or dark mode of the operating system."))
        self.theme_choice.selected.connect(theme.apply_theme)
        enable_reset_on_right_click(
            self.theme_choice, lambda: self.theme_choice.choose(theme.SYSTEM),
            lambda: settings_label(THEME_LABELS[theme.SYSTEM]))

    def _build_palette_controls(self) -> None:
        """Data colors: Standard or Color-blind (Okabe-Ito). It changes live when chosen, without restarting; Cancel
        restores the previous palette; right click goes back to Standard."""
        self._initial_palette = theme.active_palette()
        self.palette_choice = self._segmented(
            color_palettes.PALETTE_NAMES, translated_by(PALETTE_LABELS), self._initial_palette)
        bind_tooltip(self.palette_choice, lambda: self.tr("Colors of the hands, tracks and instruments. The colorblind "
                                                          "palette (Okabe-Ito) stays distinguishable with protanopia, "
                                                          "deuteranopia and tritanopia."))
        self.palette_choice.selected.connect(theme.apply_palette)
        enable_reset_on_right_click(
            self.palette_choice, lambda: self.palette_choice.choose(color_palettes.STANDARD),
            lambda: settings_label(PALETTE_LABELS[color_palettes.STANDARD]))

    def _build_high_contrast_controls(self) -> None:
        """High contrast for low vision: text and borders at 7:1, thicker focus outlines and outlined notes. It
        changes live when switched, combines with the palette and Cancel restores the previous state."""
        self._initial_high_contrast = theme.is_high_contrast()
        self.high_contrast_switch = ToggleSwitch()
        self.high_contrast_switch.setChecked(self._initial_high_contrast)
        bind_tooltip(self.high_contrast_switch, lambda: self.tr(
            "Raises the contrast of the whole interface for low vision: text and lines at least 7:1 against their "
            "background, thicker focus outlines and outlined notes. It combines with the colorblind palette."))
        self.high_contrast_switch.toggled.connect(theme.apply_high_contrast)

    def reject(self) -> None:
        """Cancel leaves the theme, the palette, the high contrast and the live microphone as they were when the
        dialog opened."""
        if theme.theme_choice() != self._initial_theme:
            theme.apply_theme(self._initial_theme)
        if theme.active_palette() != self._initial_palette:
            theme.apply_palette(self._initial_palette)
        if theme.is_high_contrast() != self._initial_high_contrast:
            theme.apply_high_contrast(self._initial_high_contrast)
        self._restore_input_device()
        if self.audio_output is not None and self._applied_output != self._initial_output:
            self.audio_output.apply_output(self._initial_output)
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

    def _build_audio_output_controls(self) -> None:
        """Driver, output device and buffer of the track mix. Each change is applied at once (the output reopens
        where it was playing); if the device does not open, the previous choice comes back with the reason, and
        Cancel restores what there was when the dialog opened."""
        self.driver_combo = QComboBox()
        self.output_device_combo = QComboBox()
        self.buffer_combo = QComboBox()
        self.output_latency_label = QLabel()
        self.output_latency_label.setObjectName("Caption")
        self.buffer_row = QWidget()
        row_layout = QHBoxLayout(self.buffer_row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(self.buffer_combo, 1)
        row_layout.addWidget(self.output_latency_label)
        if self.audio_output is None:
            return
        self._initial_output = self._applied_output = self.audio_output.output_settings
        sample_rate = self.audio_output.sample_rate
        self.buffer_combo.addItem("", AUTOMATIC_BUFFER)
        for frames in BUFFER_CHOICES:
            self.buffer_combo.addItem("", frames)
        relabel_combo(self, self.buffer_combo, lambda frames: self._buffer_label(frames, sample_rate))
        self.driver_combo.addItem(self.tr("System default"), SYSTEM_DEFAULT)
        try:
            drivers = list_host_apis()
        except CodedError as error:
            drivers = []
            self.status_label.setText(error_text(error.info))
        for driver in drivers:
            self.driver_combo.addItem(driver, driver)
        self._show_output(self._applied_output)
        self.driver_combo.activated.connect(self._on_driver_chosen)
        self.output_device_combo.activated.connect(lambda _index: self._apply_output_choice())
        self.buffer_combo.activated.connect(lambda _index: self._apply_output_choice())
        self.audio_output.output_changed.connect(self._show_output_latency)
        self.audio_output.output_failed.connect(self._show_output_failure)
        enable_reset_on_right_click(self.buffer_row, self._reset_buffer, lambda: self.tr("Automatic"))

    def _buffer_label(self, frames: int, sample_rate: int) -> str:
        if frames == AUTOMATIC_BUFFER:
            return self.tr("Automatic")
        return self.tr("%n frames ({ms} ms)", "", frames).format(
            ms=f"{buffer_milliseconds(frames, sample_rate):.1f}")

    def _fill_output_devices(self, driver: str, current: str) -> None:
        """The outputs of a driver, with the system's default first; a saved one that is not there shows as not
        connected."""
        self.output_device_combo.clear()
        self.output_device_combo.addItem(self.tr("System default"), SYSTEM_DEFAULT)
        try:
            names = list(dict.fromkeys(list_output_devices(driver)))
        except CodedError as error:
            names = []
            self.status_label.setText(error_text(error.info))
        for name in names:
            self.output_device_combo.addItem(name, name)
        if current and current not in names:
            self.output_device_combo.addItem(self.tr("{device} (not connected)").format(device=current), current)
        self.output_device_combo.setCurrentIndex(max(0, self.output_device_combo.findData(current)))

    def _show_output(self, output: OutputSettings) -> None:
        """Puts the three combos on `output` without applying anything."""
        driver_index = self.driver_combo.findData(output.host_api)
        if driver_index < 0:
            self.driver_combo.addItem(self.tr("{device} (not connected)").format(device=output.host_api),
                                      output.host_api)
            driver_index = self.driver_combo.count() - 1
        self.driver_combo.setCurrentIndex(driver_index)
        self._fill_output_devices(output.host_api, output.device)
        self.buffer_combo.setCurrentIndex(max(0, self.buffer_combo.findData(output.buffer_frames)))

    def _chosen_output(self) -> OutputSettings:
        return OutputSettings(self.driver_combo.currentData(), self.output_device_combo.currentData(),
                              self.buffer_combo.currentData())

    def _on_driver_chosen(self, _index: int) -> None:
        """Another driver lists its own outputs and starts at its default one."""
        self._fill_output_devices(self.driver_combo.currentData(), SYSTEM_DEFAULT)
        self._apply_output_choice()

    def _reset_buffer(self) -> None:
        self.buffer_combo.setCurrentIndex(self.buffer_combo.findData(AUTOMATIC_BUFFER))
        self._apply_output_choice()

    def _apply_output_choice(self) -> None:
        output = self._chosen_output()
        if output == self._applied_output:
            return
        self._applied_output = output
        self.output_latency_label.clear()
        self.audio_output.apply_output(output)

    def _show_output_latency(self, latency_seconds: float, _block_frames: int) -> None:
        self.status_label.clear()
        self.output_latency_label.setText(self.tr("Latency {ms} ms").format(ms=f"{latency_seconds * 1000:.1f}"))

    def _show_output_failure(self, info: ErrorInfo, kept: OutputSettings) -> None:
        """The chosen output did not open: the combos go back to the one that stayed, and the reason is shown."""
        self._applied_output = kept
        self._show_output(kept)
        self.output_latency_label.clear()
        self.status_label.setText(error_text(info))

    def show_audio_section(self) -> None:
        """Scrolls to the Audio section (the stuttering notice opens Settings there)."""
        if self.audio_title is not None:
            self._scroll.ensureWidgetVisible(self.buffer_row.parentWidget(), 0, theme.SPACE_3)
            self._scroll.ensureWidgetVisible(self.audio_title, 0, theme.SPACE_3)
            self.buffer_combo.setFocus()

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
        self._calibration.start(self._measure_latency, self.audio_input, self._current_output())

    def calibrate_latency_by_tapping(self) -> None:
        """Opens the manual calibration; if the user takes the value, it becomes the input latency and is saved right
        away, without going through Save."""
        if not self._select_input_device_for_calibration():
            return
        dialog = TapCalibrationDialog(self.audio_input, output_settings=self._current_output(), parent=self)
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

    def _current_output(self) -> OutputSettings:
        """Where the app sounds now: the output tried here, or the saved one without a mixer to try it on."""
        return self._applied_output if self.audio_output is not None else self.settings.audio_output

    @staticmethod
    def _measure_latency(audio_input: AudioInput, output: OutputSettings) -> tuple[float, str]:
        """The latency in ms and the failure text (empty if it measured); runs in the background thread."""
        try:
            return calibrate_input_latency(audio_input, output), ""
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
        self.parallel_choice = self._segmented(
            resource_budget.PARALLEL_MODES, translated_by(PARALLEL_LABELS), self.settings.parallel_mode)
        self.parallel_label = QLabel()
        bind_text(self.parallel_label, lambda: self.tr("Parallel jobs"))
        for widget in (self.parallel_label, self.parallel_choice):
            bind_tooltip(widget, self._parallel_tooltip)
        enable_reset_on_right_click(
            self.parallel_choice, lambda: self.parallel_choice.choose(resource_budget.AUTOMATIC),
            lambda: settings_label(PARALLEL_LABELS[resource_budget.AUTOMATIC]))
        self.manual_gpu_slider, self.manual_gpu_row = self._manual_jobs_slider(
            self.settings.manual_gpu_jobs, resource_budget.MAX_MANUAL_GPU_JOBS, resource_budget.DEFAULT_MANUAL_GPU_JOBS)
        self.manual_cpu_slider, self.manual_cpu_row = self._manual_jobs_slider(
            self.settings.manual_cpu_jobs, resource_budget.MAX_MANUAL_CPU_JOBS, resource_budget.DEFAULT_MANUAL_CPU_JOBS)
        self.manual_gpu_label = QLabel()
        bind_text(self.manual_gpu_label, lambda: self.tr("AI jobs at once (manual)"))
        self.manual_cpu_label = QLabel()
        bind_text(self.manual_cpu_label, lambda: self.tr("CPU jobs at once (manual)"))
        self.parallel_choice.selected.connect(self._sync_manual_enabled)
        self._sync_manual_enabled()

    def _build_engine_controls(self) -> None:
        """Separation quality (the overlap passes of the separation models) and the limit of CPU threads the engines
        may use (0 shows "All"). Right click resets each control."""
        default_quality = self.settings.default_separation_quality
        self.quality_choice = self._segmented(
            engine_options.QUALITY_CHOICES, translated_by(QUALITY_LABELS), self.settings.separation_quality)
        self.quality_label = QLabel()
        bind_text(self.quality_label, lambda: self.tr("Separation quality"))
        for widget in (self.quality_label, self.quality_choice):
            bind_tooltip(widget, self._quality_tooltip)
        enable_reset_on_right_click(
            self.quality_choice, lambda: self.quality_choice.choose(default_quality),
            lambda: settings_label(QUALITY_LABELS[default_quality]))
        self.threads_slider = QSlider(Qt.Orientation.Horizontal)
        cores = len(device.available_cpus())
        self._all_threads_step = cores + 1
        self.threads_slider.setRange(1, self._all_threads_step)
        self.threads_slider.setValue(self._threads_step(self.settings.cpu_thread_limit))
        self.threads_row = self._slider_row(
            self.threads_slider,
            lambda step: self.tr("All") if step == self._all_threads_step else str(step))
        self.threads_label = QLabel()
        bind_text(self.threads_label, lambda: self.tr("CPU threads for the engines"))
        for widget in (self.threads_label, self.threads_row):
            bind_tooltip(widget, self._threads_tooltip)
        enable_reset_on_right_click(self.threads_row, lambda: self.threads_slider.setValue(self._all_threads_step),
                                    lambda: self.tr("All"))

    def _build_grouping_controls(self) -> None:
        """When a family of instruments is split into them: how much of its sound they must explain, and what to do
        when the rule says to split."""
        self.split_threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self.split_threshold_slider.setRange(grouping.MIN_SPLIT_THRESHOLD_PERCENT,
                                             grouping.MAX_SPLIT_THRESHOLD_PERCENT)
        self.split_threshold_slider.setValue(self.settings.split_threshold_percent)
        self.split_threshold_row = self._slider_row(
            self.split_threshold_slider, lambda percent: f"{percent} %")
        enable_reset_on_right_click(
            self.split_threshold_row,
            lambda: self.split_threshold_slider.setValue(grouping.DEFAULT_SPLIT_THRESHOLD_PERCENT),
            lambda: f"{grouping.DEFAULT_SPLIT_THRESHOLD_PERCENT} %")
        self.split_mode_choice = self._segmented(
            grouping.SPLIT_MODES, translated_by(SPLIT_MODE_LABELS), self.settings.split_mode)

    def _build_others_separation_controls(self) -> None:
        """Whether an import on the processor splits "other" into its instruments at once or leaves it on demand. With
        a GPU it always does, so the switch is on and disabled; it follows the processor chosen above."""
        self._others_choice_on_cpu = self.settings.is_others_separation_on_cpu
        self.others_switch = ToggleSwitch()
        self.others_label = QLabel()
        bind_text(self.others_label, lambda: self.tr("Split the background mix at import"))
        for widget in (self.others_label, self.others_switch):
            bind_tooltip(widget, self._others_tooltip)
        self.others_switch.toggled.connect(self._remember_others_choice)
        self.device_choice.selected.connect(self._sync_others_switch)
        self._sync_others_switch()

    def _is_device_choice_on_cpu(self) -> bool:
        return device.resolves_to_cpu(device.merge_preference(self.device_choice.current()), device.has_gpu_driver())

    def _sync_others_switch(self) -> None:
        is_on_cpu = self._is_device_choice_on_cpu()
        self.others_switch.blockSignals(True)
        self.others_switch.setChecked(self._others_choice_on_cpu or not is_on_cpu)
        self.others_switch.blockSignals(False)
        self.others_switch.setEnabled(is_on_cpu)
        self.others_label.setEnabled(is_on_cpu)

    def _remember_others_choice(self, is_checked: bool) -> None:
        self._others_choice_on_cpu = is_checked

    def _others_tooltip(self) -> str:
        if not self._is_device_choice_on_cpu():
            return self.tr("With a graphics card every import splits the background mix into its instruments right "
                           "away.")
        return self.tr("On: every import also splits the background mix into piano, guitar and the rest, which on the "
                       "processor can take longer than everything else together. Off: the import skips it and the "
                       "Steps panel of each work shows it as On demand, with a Do button.")

    def _threads_step(self, thread_limit: int) -> int:
        """The slider step of a saved limit: 1 to the number of cores, and the last step (at the right) is All, which
        is saved as 0."""
        return min(thread_limit, self._all_threads_step - 1) if thread_limit > 0 else self._all_threads_step

    def _quality_tooltip(self) -> str:
        return self.tr("How many passes the separation models make over the audio. Maximum is the most careful and the "
                       "slowest; Fast makes a single pass, which on a computer without a graphics card is several "
                       "times quicker. Every work is separated in full in any case. Maximum is the default with a "
                       "graphics card and Fast without one.")

    def _threads_tooltip(self) -> str:
        return self.tr("The most processor threads the engines may use, so the computer stays usable while they work. "
                       "All lets each engine pick what suits this machine.")

    def _manual_jobs_slider(self, value: int, maximum: int, default: int) -> tuple[QSlider, QWidget]:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(1, maximum)
        slider.setValue(value)
        row = self._slider_row(slider, str)
        enable_reset_on_right_click(row, lambda: slider.setValue(default), str(default))
        return slider, row

    def _sync_manual_enabled(self) -> None:
        is_manual = self.parallel_choice.current() == resource_budget.MANUAL
        for widget in (self.manual_gpu_row, self.manual_cpu_row, self.manual_gpu_label, self.manual_cpu_label):
            widget.setEnabled(is_manual)

    def _parallel_tooltip(self) -> str:
        return self.tr("Automatic starts more jobs at once while the free GPU memory, RAM and cores of this machine "
                       "allow it, leaving alone what other programs use. Manual uses the fixed numbers below.")

    def _build_update_controls(self, updater: UpdateController | None) -> None:
        """The Updates block: the result of a manual check in place (the same panel as the update card) and the 2
        switches. Checking only asks the project's GitHub page for the latest release; installing automatically is
        off until the person turns it on."""
        is_allowed = updates.is_update_check_allowed()
        self.check_updates_switch = ToggleSwitch()
        self.check_updates_switch.setChecked(self.settings.is_update_check_automatic and is_allowed)
        self.install_updates_switch = ToggleSwitch()
        self.install_updates_switch.setChecked(self.settings.is_update_install_automatic and is_allowed)
        for switch in (self.check_updates_switch, self.install_updates_switch):
            switch.setEnabled(is_allowed)
        bind_tooltip(self.check_updates_switch, self._update_check_tooltip)
        bind_tooltip(self.install_updates_switch, self._update_install_tooltip)
        self.update_panel = None if updater is None else UpdatePanel(updater, is_card=False)
        rows = QVBoxLayout()
        rows.setSpacing(theme.SPACE_3)
        if self.update_panel is not None:
            rows.addWidget(self.update_panel)
            self.update_panel.setEnabled(is_allowed)
        for switch, label_text, help_text in (
                (self.check_updates_switch, lambda: self.tr("Check for updates automatically"),
                 lambda: self.tr("Looks for a new version when the app starts and once a day. It never downloads "
                                 "anything by itself.")),
                (self.install_updates_switch, lambda: self.tr("Install updates automatically"),
                 lambda: self.tr("Downloads and installs a new version in the background, with the same checks. You "
                                 "only get a notice to restart."))):
            row = QHBoxLayout()
            row.setSpacing(theme.SPACE_3)
            text_label = QLabel()
            text_label.setWordWrap(True)
            bind_text(text_label, label_text)
            help_label = QLabel()
            help_label.setObjectName("Caption")
            help_label.setWordWrap(True)
            bind_text(help_label, help_text)
            column = QVBoxLayout()
            column.setSpacing(0)
            column.addWidget(text_label)
            column.addWidget(help_label)
            row.addLayout(column, 1)
            row.addWidget(switch, 0, Qt.AlignmentFlag.AlignTop)
            rows.addLayout(row)
        self.update_box = QWidget()
        self.update_box.setLayout(rows)
        rows.setContentsMargins(0, 0, 0, 0)

    def _update_check_tooltip(self) -> str:
        if not updates.is_update_check_allowed():
            return self.tr("Turned off for this installation by the ZAPADA_NO_UPDATE_CHECK variable")
        return self.tr("The installed app asks the project's GitHub page for the latest release when it starts and "
                       "once a day. Nothing about you or your works is sent.")

    def _update_install_tooltip(self) -> str:
        if not updates.is_update_check_allowed():
            return self.tr("Turned off for this installation by the ZAPADA_NO_UPDATE_CHECK variable")
        return self.tr("A new version is downloaded and installed in the background, with the same signature and "
                       "checksum checks, and you choose when to restart. A version you skipped is left alone.")

    def _device_tooltip(self) -> str:
        return self.tr("Transcription, beat tracking, separation and lyrics use the GPU when there is one "
                       "(NVIDIA, AMD, Intel or Apple). CPU only is slower but works on any computer.")

    def save(self) -> bool:
        """Saves the choices; returns True if the language changed (the window applies it at once)."""
        language = self.language_combo.currentData()
        has_language_changed = language != self.settings.language
        self.settings.language = language
        self.settings.color_palette = self.palette_choice.current()
        self.settings.theme = self.theme_choice.current()
        self.settings.high_contrast = self.high_contrast_switch.isChecked()
        self.settings.default_source = self.source_combo.currentData()
        self.settings.default_lookahead = self.lookahead_slider.value() / LOOKAHEAD_STEPS_PER_SECOND
        self.settings.fullscreen_keyboard = self.fullscreen_choice.current()
        self.settings.bar_layout = self.bar_layout_combo.currentData()
        self.settings.anticipation_seconds = self.anticipation_slider.value() / CUE_STEPS_PER_SECOND
        self.settings.anticipation = self.anticipation_choice.current()
        self.settings.transcription_device = self.device_choice.current()
        self.settings.separation_quality = self.quality_choice.current()
        self.settings.is_others_separation_on_cpu = self._others_choice_on_cpu
        self.settings.cpu_thread_limit = (
            0 if self.threads_slider.value() == self._all_threads_step else self.threads_slider.value())
        self.settings.split_threshold_percent = self.split_threshold_slider.value()
        self.settings.split_mode = self.split_mode_choice.current()
        self.settings.parallel_mode = self.parallel_choice.current()
        self.settings.manual_gpu_jobs = self.manual_gpu_slider.value()
        self.settings.manual_cpu_jobs = self.manual_cpu_slider.value()
        if self.check_updates_switch.isEnabled():
            self.settings.is_update_check_automatic = self.check_updates_switch.isChecked()
            self.settings.is_update_install_automatic = self.install_updates_switch.isChecked()
        if self.audio_output is not None:
            self.settings.audio_output = self._applied_output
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
