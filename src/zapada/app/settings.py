"""Preferencias globales (QSettings, organización "zapada") y su diálogo; también recuerda posición y
velocidad por obra y el tamaño de las partes de la vista."""
from __future__ import annotations

import hashlib
from pathlib import Path

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QSettings, Qt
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

from zapada.app.dialogs.tap_calibration_dialog import TapCalibrationDialog
from zapada.app.i18n import DEFAULT_LANGUAGE, LANGUAGES
from zapada.app.library.library_folder import ask_library_folder
from zapada.app.player.input_services import MidiService
from zapada.app.player.pitch_speed import DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ, clamp_fine_cents, clamp_reference_hz
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import color_palettes, theme
from zapada.app.ui.live_text import bind_text, bind_tooltip, on_language_change
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.workers import LatestTask
from zapada.app.viewers.voice.karaoke_style import COLOR_FIELDS, KaraokeStyle, style_field_names, style_with
from zapada.app.work.key_lights import DEFAULT_GUIDE_CHANNEL, FIRST_GUIDE_CHANNEL, LAST_GUIDE_CHANNEL
from zapada.audio.audio_input import SYSTEM_DEFAULT_DEVICE, AudioInput
from zapada.audio.latency_calibration import calibrate_input_latency
from zapada.audio.midi_io import AUTO_PORT, NO_PORT, list_ports, port_identity
from zapada.errors import CodedError
from zapada.runtime import device, locations, resource_budget
from zapada.works import library
from zapada.works.view_state import (
    DEFAULT_LOOKAHEAD_SECONDS,
    MAX_LOOKAHEAD_SECONDS,
    MIN_LOOKAHEAD_SECONDS,
    STAGE_SIZE_COUNT,
    clamp_lookahead,
)

ORGANIZATION = "zapada"
APPLICATION = "zapada"
SOURCE_CHOICES = ("auto", *tuple(library.NOTE_SOURCES))
FULLSCREEN_KEYBOARD_CHOICES = ("hidden", "overlay", "floating", "below")
FULLSCREEN_KEYBOARD_LABELS = {
    "hidden": QT_TRANSLATE_NOOP("Settings", "Hidden"),
    "overlay": QT_TRANSLATE_NOOP("Settings", "Over the video keys"),
    "floating": QT_TRANSLATE_NOOP("Settings", "Floating panel"),
    "below": QT_TRANSLATE_NOOP("Settings", "Below the video"),
}
DEVICE_LABELS = {
    device.AUTO: QT_TRANSLATE_NOOP("Settings", "Automatic (GPU if available)"),
    device.CPU: QT_TRANSLATE_NOOP("Settings", "CPU only"),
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
SOURCE_LABELS = {
    "auto": QT_TRANSLATE_NOOP("Settings", "Best available"),
    "piano-stem": QT_TRANSLATE_NOOP("Settings", "Separated piano"),
    "audio": QT_TRANSLATE_NOOP("Settings", "Audio"),
    "notation": QT_TRANSLATE_NOOP("Settings", "Score (notation)"),
    "omr": QT_TRANSLATE_NOOP("Settings", "Score (OMR)"),
    "midi": QT_TRANSLATE_NOOP("Settings", "MIDI file"),
}


def settings_label(text: str) -> str:
    return QCoreApplication.translate("Settings", text)


def work_key(root: Path) -> str:
    return hashlib.sha1(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:16]


class AppSettings:
    """Lectura y escritura tipadas sobre QSettings; los valores inválidos vuelven al de omisión."""

    def __init__(self, store: QSettings | None = None) -> None:
        self.store = store or QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, ORGANIZATION,
                                        APPLICATION)

    def _text(self, key: str, default: str, choices) -> str:
        value = str(self.store.value(key, default))
        return value if value in choices else default

    def _float(self, key: str, default: float) -> float:
        try:
            return float(self.store.value(key, default))
        except (TypeError, ValueError):
            return default

    @property
    def language(self) -> str:
        return self._text("interface/language", DEFAULT_LANGUAGE, LANGUAGES)

    @language.setter
    def language(self, value: str) -> None:
        self.store.setValue("interface/language", value)

    @property
    def color_palette(self) -> str:
        """Paleta de los colores de datos (manos, pistas, instrumentos): `standard` o `colorblind` (Okabe-Ito)."""
        return self._text("interface/color_palette", color_palettes.STANDARD, color_palettes.PALETTE_NAMES)

    @color_palette.setter
    def color_palette(self, value: str) -> None:
        self.store.setValue("interface/color_palette", value)

    @property
    def theme(self) -> str:
        """El tema de la interfaz (theme.THEME_CHOICES); por omisión sigue al sistema."""
        return self._text("interface/theme", theme.SYSTEM, theme.THEME_CHOICES)

    @theme.setter
    def theme(self, value: str) -> None:
        self.store.setValue("interface/theme", value)

    @property
    def default_source(self) -> str:
        return self._text("view/default_source", "auto", SOURCE_CHOICES)

    @default_source.setter
    def default_source(self, value: str) -> None:
        self.store.setValue("view/default_source", value)

    @property
    def transcription_device(self) -> str:
        """Procesador de la transcripción y del seguimiento de pulsos: `auto` (GPU si hay) o `cpu`."""
        return self._text("processing/device", device.AUTO, device.SETTING_CHOICES)

    @transcription_device.setter
    def transcription_device(self, value: str) -> None:
        self.store.setValue("processing/device", value)

    @property
    def parallel_mode(self) -> str:
        """Trabajos en paralelo: `automatic` (según VRAM, RAM y núcleos libres) o `manual` (cupos fijos)."""
        return self._text("processing/parallel_mode", resource_budget.AUTOMATIC, resource_budget.PARALLEL_MODES)

    @parallel_mode.setter
    def parallel_mode(self, value: str) -> None:
        self.store.setValue("processing/parallel_mode", value)

    def _count(self, key: str, default: int, maximum: int) -> int:
        try:
            return max(1, min(maximum, int(self.store.value(key, default))))
        except (TypeError, ValueError):
            return default

    @property
    def manual_gpu_jobs(self) -> int:
        return self._count("processing/manual_gpu_jobs", resource_budget.DEFAULT_MANUAL_GPU_JOBS,
                           resource_budget.MAX_MANUAL_GPU_JOBS)

    @manual_gpu_jobs.setter
    def manual_gpu_jobs(self, value: int) -> None:
        self.store.setValue("processing/manual_gpu_jobs", value)

    @property
    def manual_cpu_jobs(self) -> int:
        return self._count("processing/manual_cpu_jobs", resource_budget.DEFAULT_MANUAL_CPU_JOBS,
                           resource_budget.MAX_MANUAL_CPU_JOBS)

    @manual_cpu_jobs.setter
    def manual_cpu_jobs(self, value: int) -> None:
        self.store.setValue("processing/manual_cpu_jobs", value)

    @property
    def parallel_setting(self) -> resource_budget.ParallelSetting:
        return resource_budget.ParallelSetting(self.parallel_mode, self.manual_gpu_jobs, self.manual_cpu_jobs)

    @property
    def default_lookahead(self) -> float:
        return clamp_lookahead(self._float("view/default_lookahead", DEFAULT_LOOKAHEAD_SECONDS))

    @default_lookahead.setter
    def default_lookahead(self, value: float) -> None:
        self.store.setValue("view/default_lookahead", clamp_lookahead(value))

    @property
    def fullscreen_keyboard(self) -> str:
        return self._text("view/fullscreen_keyboard", "floating", FULLSCREEN_KEYBOARD_CHOICES)

    @fullscreen_keyboard.setter
    def fullscreen_keyboard(self, value: str) -> None:
        self.store.setValue("view/fullscreen_keyboard", value)

    @property
    def floating_keyboard_geometry(self) -> tuple[float, float, float, float] | None:
        """Posición y tamaño del teclado flotante como fracciones de la pantalla (x, y, ancho, alto)."""
        raw = self.store.value("view/floating_keyboard_geometry", [])
        try:
            values = tuple(float(value) for value in (raw if isinstance(raw, list) else [raw]))
        except (TypeError, ValueError):
            return None
        if len(values) != 4 or not all(0.0 <= value <= 1.0 for value in values) or values[2] <= 0 or values[3] <= 0:
            return None
        return values

    @floating_keyboard_geometry.setter
    def floating_keyboard_geometry(self, value: tuple[float, float, float, float] | None) -> None:
        if value is None:
            self.store.remove("view/floating_keyboard_geometry")
        else:
            self.store.setValue("view/floating_keyboard_geometry", [round(float(part), 5) for part in value])

    def splitter_sizes(self, roll_mode: str) -> list[int]:
        raw = self.store.value(f"layout/stage_{roll_mode}", [])
        try:
            sizes = [int(value) for value in (raw if isinstance(raw, list) else [raw])]
        except (TypeError, ValueError):
            return []
        return sizes if len(sizes) == STAGE_SIZE_COUNT and all(size >= 0 for size in sizes) else []

    def set_splitter_sizes(self, roll_mode: str, sizes: list[int]) -> None:
        self.store.setValue(f"layout/stage_{roll_mode}", [int(size) for size in sizes])

    @property
    def sidebar_collapsed(self) -> bool:
        return str(self.store.value("layout/sidebar_collapsed", "false")).lower() == "true"

    @sidebar_collapsed.setter
    def sidebar_collapsed(self, value: bool) -> None:
        self.store.setValue("layout/sidebar_collapsed", "true" if value else "false")

    @property
    def sidebar_page(self) -> str:
        return str(self.store.value("layout/sidebar_page", "tracks"))

    @property
    def has_sidebar_page(self) -> bool:
        """Si la persona ya eligió a mano una sección de la barra (si no, manda la de omisión: Pistas)."""
        return self.store.contains("layout/sidebar_page")

    @sidebar_page.setter
    def sidebar_page(self, value: str) -> None:
        self.store.setValue("layout/sidebar_page", value)

    def work_position(self, root: Path) -> float:
        return max(0.0, self._float(f"works/{work_key(root)}/position", 0.0))

    def work_speed(self, root: Path) -> int:
        return int(self._float(f"works/{work_key(root)}/speed", 100))

    def work_is_coupled(self, root: Path) -> bool:
        """Si la obra se practica con altura y tempo acoplados."""
        return str(self.store.value(f"works/{work_key(root)}/coupled", "false")) == "true"

    def set_work_state(self, root: Path, position: float, speed: int, is_coupled: bool = False) -> None:
        key = work_key(root)
        self.store.setValue(f"works/{key}/coupled", "true" if is_coupled else "false")
        self.store.setValue(f"works/{key}/position", round(float(position), 2))
        self.store.setValue(f"works/{key}/speed", int(speed))

    def work_fine_cents(self, root: Path) -> int:
        """Afinación fina de la obra en cents (-50 a +50); 0 si nunca se tocó."""
        return clamp_fine_cents(self._float(f"works/{work_key(root)}/fine_cents", DEFAULT_FINE_CENTS))

    def work_reference_hz(self, root: Path) -> int:
        """La de la obra, en Hz (415 a 466); 440 si nunca se tocó."""
        return clamp_reference_hz(self._float(f"works/{work_key(root)}/reference_hz", DEFAULT_REFERENCE_HZ))

    def set_work_tuning(self, root: Path, fine_cents: int, reference_hz: int) -> None:
        key = work_key(root)
        self.store.setValue(f"works/{key}/fine_cents", int(fine_cents))
        self.store.setValue(f"works/{key}/reference_hz", int(reference_hz))

    @property
    def input_device(self) -> str:
        """Micrófono de entrada: vacío (el del sistema) o el nombre del dispositivo."""
        return str(self.store.value("audio/input_device", SYSTEM_DEFAULT_DEVICE))

    @input_device.setter
    def input_device(self, value: str) -> None:
        self.store.setValue("audio/input_device", value)

    @property
    def input_latency_ms(self) -> float:
        """Latencia de la entrada medida en la calibración (ms); 0 si no se calibró."""
        return max(0.0, self._float("audio/input_latency_ms", 0.0))

    @input_latency_ms.setter
    def input_latency_ms(self, value: float) -> None:
        self.store.setValue("audio/input_latency_ms", round(float(value), 1))

    @property
    def take_camera_id(self) -> str:
        """La cámara con que se graban las tomas (COMP-04); vacío es sin cámara."""
        return str(self.store.value("camera/take_device", ""))

    @take_camera_id.setter
    def take_camera_id(self, value: str) -> None:
        self.store.setValue("camera/take_device", value)

    @property
    def tuner_reference_hz(self) -> int:
        """La de referencia del afinador, en Hz (415 a 466)."""
        return clamp_reference_hz(self._float("tuner/reference_hz", DEFAULT_REFERENCE_HZ))

    @tuner_reference_hz.setter
    def tuner_reference_hz(self, value: int) -> None:
        self.store.setValue("tuner/reference_hz", clamp_reference_hz(value))

    @property
    def tuner_instrument(self) -> str:
        """Instrumento del afinador: vacío (cromático) o el id de la ficha."""
        return str(self.store.value("tuner/instrument", ""))

    @tuner_instrument.setter
    def tuner_instrument(self, value: str) -> None:
        self.store.setValue("tuner/instrument", value)

    def forget_work(self, root: Path) -> None:
        """Borra lo que se recordaba de la obra (posición, velocidad y modo de altura y tempo)."""
        self.store.remove(f"works/{work_key(root)}")

    @property
    def midi_input(self) -> str:
        """Teclado MIDI de entrada: `auto` (el único que haya), vacío (ninguno) o el nombre del puerto."""
        return str(self.store.value("midi/input", AUTO_PORT))

    @midi_input.setter
    def midi_input(self, value: str) -> None:
        self.store.setValue("midi/input", value)

    @property
    def midi_output(self) -> str:
        """Salida MIDI a la que va la mano que no se practica; vacío (ninguna) por omisión, nunca se elige sola."""
        return str(self.store.value("midi/output", NO_PORT))

    @midi_output.setter
    def midi_output(self, value: str) -> None:
        self.store.setValue("midi/output", value)

    @property
    def midi_guide_channel(self) -> int:
        """Canal (1 a 16) por el que se mandan las teclas iluminadas a la salida MIDI elegida."""
        value = self.store.value("midi/guide_channel", DEFAULT_GUIDE_CHANNEL, type=int)
        return min(max(int(value), FIRST_GUIDE_CHANNEL), LAST_GUIDE_CHANNEL)

    @midi_guide_channel.setter
    def midi_guide_channel(self, value: int) -> None:
        self.store.setValue("midi/guide_channel", int(value))

    @property
    def jobs_visible(self) -> bool:
        return str(self.store.value("view/jobs_visible", "false")).lower() == "true"

    @jobs_visible.setter
    def jobs_visible(self, value: bool) -> None:
        self.store.setValue("view/jobs_visible", "true" if value else "false")

    @property
    def jobs_height(self) -> int:
        """Alto del panel de trabajos en píxeles lógicos; 0 si todavía no se ajustó."""
        return max(0, int(self._float("view/jobs_height", 0)))

    @jobs_height.setter
    def jobs_height(self, value: int) -> None:
        self.store.setValue("view/jobs_height", int(value))

    @property
    def karaoke_style(self) -> KaraokeStyle:
        """El aspecto del karaoke (LYR-07); un valor fuera de rango se lleva al rango y uno inválido vuelve al de
        fábrica."""
        style = KaraokeStyle()
        for name in style_field_names():
            stored = self.store.value(f"karaoke/{name}")
            if stored is None:
                continue
            if name in COLOR_FIELDS:
                style = style_with(style, name, str(stored))
            else:
                try:
                    style = style_with(style, name, int(float(stored)))
                except (TypeError, ValueError):
                    continue
        return style

    @karaoke_style.setter
    def karaoke_style(self, style: KaraokeStyle) -> None:
        for name in style_field_names():
            self.store.setValue(f"karaoke/{name}", getattr(style, name))


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent: QWidget | None = None,
                 audio_input: AudioInput | None = None, midi: MidiService | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.audio_input = audio_input
        self.midi = midi
        self.input_latency_ms = settings.input_latency_ms
        self.setWindowTitle(self.tr("Settings"))
        self.setMinimumWidth(640)
        self.language_combo = QComboBox()
        for code, name in LANGUAGES.items():
            self.language_combo.addItem(name, code)
        self.language_combo.setCurrentIndex(self.language_combo.findData(settings.language))
        self._build_theme_controls()
        self._build_palette_controls()
        self.source_combo = QComboBox()
        for code in SOURCE_CHOICES:
            self.source_combo.addItem(settings_label(SOURCE_LABELS[code]), code)
        self.source_combo.setCurrentIndex(self.source_combo.findData(settings.default_source))
        self.lookahead_spin = QDoubleSpinBox()
        self.lookahead_spin.setRange(MIN_LOOKAHEAD_SECONDS, MAX_LOOKAHEAD_SECONDS)
        self.lookahead_spin.setSingleStep(0.5)
        self.lookahead_spin.setDecimals(1)
        self.lookahead_spin.setSuffix(" s")
        self.lookahead_spin.setValue(settings.default_lookahead)
        enable_reset_on_right_click(
            self.lookahead_spin, lambda: self.lookahead_spin.setValue(DEFAULT_LOOKAHEAD_SECONDS),
            f"{DEFAULT_LOOKAHEAD_SECONDS:.1f} s")
        self.fullscreen_combo = QComboBox()
        for code in FULLSCREEN_KEYBOARD_CHOICES:
            self.fullscreen_combo.addItem(settings_label(FULLSCREEN_KEYBOARD_LABELS[code]), code)
        self.fullscreen_combo.setCurrentIndex(self.fullscreen_combo.findData(settings.fullscreen_keyboard))
        self.device_combo = QComboBox()
        for code in device.SETTING_CHOICES:
            self.device_combo.addItem("", code)
        self.device_combo.setCurrentIndex(self.device_combo.findData(settings.transcription_device))
        on_language_change(self.device_combo, self._apply_device_labels)
        self._apply_device_labels()
        device_label = QLabel()
        bind_text(device_label, lambda: self.tr("Transcription processor"))
        bind_tooltip(device_label, self._device_tooltip)
        bind_tooltip(self.device_combo, self._device_tooltip)
        self._build_parallel_controls()
        self._build_library_controls()
        self.midi_input_combo = QComboBox()
        self.midi_output_combo = QComboBox()
        self.midi_guide_spin = QSpinBox()
        self.midi_guide_spin.setRange(FIRST_GUIDE_CHANNEL, LAST_GUIDE_CHANNEL)
        self.midi_guide_spin.setValue(self.settings.midi_guide_channel)
        self.midi_status = QLabel()
        self.midi_status.setObjectName("Caption")
        self.midi_status.setWordWrap(True)
        self._fill_midi_combos()
        self._build_audio_input_controls()
        title = QLabel(self.tr("Settings"))
        title.setObjectName("Title")
        groups = QVBoxLayout()
        groups.setSpacing(theme.SPACE_3)
        groups.addWidget(self._section_title(self.tr("GENERAL")))
        groups.addLayout(self._form_of((
            (self.tr("Language"), self.language_combo), (self.tr("Theme"), self.theme_combo),
            (self.tr("Colors"), self.palette_combo))))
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
            (device_label, self.device_combo), (self.parallel_label, self.parallel_combo),
            (self.manual_gpu_label, self.manual_gpu_spin), (self.manual_cpu_label, self.manual_cpu_spin))))
        groups.addWidget(self._section_title(self.tr("MIDI KEYBOARD")))
        groups.addLayout(self._form_of((
            (self.tr("MIDI keyboard (input)"), self.midi_input_combo),
            (self.tr("MIDI output (other hand, key lights)"), self.midi_output_combo),
            (self.tr("Key lights channel"), self.midi_guide_spin))))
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
        content_layout.addWidget(self.midi_status)
        content_layout.addWidget(hint)
        content_layout.addStretch(1)
        # Con la pantalla baja el contenido se desplaza en vez de apretar los controles hasta cortarles el texto.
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
        """Tema: según el sistema, oscuro o claro. Cambia en vivo al elegir, sin reiniciar; Cancelar devuelve el de
        antes; clic derecho vuelve a Según el sistema."""
        self._initial_theme = theme.theme_choice()
        self.theme_combo = QComboBox()
        for code in theme.THEME_CHOICES:
            self.theme_combo.addItem("", code)
        self.theme_combo.setCurrentIndex(self.theme_combo.findData(self._initial_theme))
        on_language_change(self.theme_combo, self._apply_theme_labels)
        self._apply_theme_labels()
        bind_tooltip(self.theme_combo, lambda: self.tr("Light or dark interface. Follow the system changes along with "
                                                       "the light or dark mode of the operating system."))
        self.theme_combo.currentIndexChanged.connect(self._preview_theme)
        enable_reset_on_right_click(
            self.theme_combo, lambda: self.theme_combo.setCurrentIndex(self.theme_combo.findData(theme.SYSTEM)),
            lambda: settings_label(THEME_LABELS[theme.SYSTEM]))

    def _apply_theme_labels(self) -> None:
        for index in range(self.theme_combo.count()):
            self.theme_combo.setItemText(index, settings_label(THEME_LABELS[self.theme_combo.itemData(index)]))

    def _preview_theme(self) -> None:
        theme.apply_theme(self.theme_combo.currentData())

    def _build_palette_controls(self) -> None:
        """Colores de datos: Estándar o Daltonismo (Okabe-Ito). Cambia en vivo al elegir, sin reiniciar; Cancelar
        devuelve la paleta de antes; clic derecho vuelve a Estándar."""
        self._initial_palette = theme.active_palette()
        self.palette_combo = QComboBox()
        for code in color_palettes.PALETTE_NAMES:
            self.palette_combo.addItem("", code)
        self.palette_combo.setCurrentIndex(self.palette_combo.findData(self._initial_palette))
        on_language_change(self.palette_combo, self._apply_palette_labels)
        self._apply_palette_labels()
        bind_tooltip(self.palette_combo, lambda: self.tr("Colors of the hands, tracks and instruments. The colorblind "
                                                         "palette (Okabe-Ito) stays distinguishable with protanopia, "
                                                         "deuteranopia and tritanopia."))
        self.palette_combo.currentIndexChanged.connect(self._preview_palette)
        enable_reset_on_right_click(
            self.palette_combo, lambda: self.palette_combo.setCurrentIndex(
                self.palette_combo.findData(color_palettes.STANDARD)),
            lambda: settings_label(PALETTE_LABELS[color_palettes.STANDARD]))

    def _apply_palette_labels(self) -> None:
        for index in range(self.palette_combo.count()):
            self.palette_combo.setItemText(index, settings_label(PALETTE_LABELS[self.palette_combo.itemData(index)]))

    def _preview_palette(self) -> None:
        theme.apply_palette(self.palette_combo.currentData())

    def reject(self) -> None:
        """Cancelar deja el tema y la paleta como estaban al abrir los Ajustes."""
        if theme.theme_choice() != self._initial_theme:
            theme.apply_theme(self._initial_theme)
        if theme.active_palette() != self._initial_palette:
            theme.apply_palette(self._initial_palette)
        super().reject()

    def _build_library_controls(self) -> None:
        """La carpeta de la biblioteca: donde van los proyectos y las obras rápidas. Se elige con un selector de carpetas;
        clic derecho vuelve a la de por defecto. Si ZAPADA_LIBRARY_DIR manda, el selector queda apagado."""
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
        enable_reset_on_right_click(self.library_row, self.reset_library_folder, lambda: str(locations.default_library_dir()))

    def _show_library_caption(self) -> None:
        """Dónde quedan los proyectos y las obras rápidas: las carpetas reales, no un nombre fijo."""
        if self.library_folder == self._saved_library_folder:
            projects, quick = locations.projects_dir(), locations.quick_dir()
        else:
            projects = self.library_folder / locations.PROJECTS_FOLDER_NAME
            quick = self.library_folder / locations.QUICK_FOLDER_NAME
        self.library_caption.setText(self.tr("Projects: {projects}\nQuick works: {quick}\nExisting works are not moved.")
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
        """Micrófono del afinador y de la evaluación, y la calibración de su latencia (clics por los parlantes que
        vuelven por el micrófono)."""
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
        self.tap_calibrate_button.setToolTip(self.tr("Tap along with a regular click, with a key, the MIDI keyboard or "
                                                     "the microphone, and use the median offset."))
        self.tap_calibrate_button.clicked.connect(self.calibrate_latency_by_tapping)
        row_layout.addWidget(self.tap_calibrate_button)
        self._calibration = LatestTask("calibración de la latencia de entrada", self)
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
            self.midi_status.setText(error_text(error.info))
        for name in names:
            self.input_device_combo.addItem(name, name)
        if saved and saved not in names:
            self.input_device_combo.addItem(self.tr("{port} (not connected)").format(port=saved), saved)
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
        """Mide con el micrófono elegido ahora (sin guardarlo todavía) en segundo plano: dura unos 4 segundos."""
        if self.audio_input is None or self._calibration.is_running:
            return
        self.audio_input.select_device(self.input_device_combo.currentData())
        self.calibrate_button.setEnabled(False)
        self.latency_label.setText(self.tr("Measuring..."))
        self._calibration.start(self._measure_latency, self.audio_input)

    def calibrate_latency_by_tapping(self) -> None:
        """Abre la calibración a mano; si la persona usa el valor, queda como la latencia de entrada y se guarda en
        el acto, sin pasar por Guardar."""
        if self.audio_input is not None:
            self.audio_input.select_device(self.input_device_combo.currentData())
        dialog = TapCalibrationDialog(self.audio_input, self.midi, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.latency_ms is not None:
            self.input_latency_ms = dialog.latency_ms
            self.settings.input_latency_ms = dialog.latency_ms
            self.midi_status.clear()
            self._show_latency()

    @staticmethod
    def _measure_latency(audio_input: AudioInput) -> tuple[float, str]:
        """La latencia en ms y el texto de la falla (vacío si midió); corre en el hilo de fondo."""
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
        self.midi_status.clear()
        self.calibrate_button.setEnabled(True)
        self._show_latency()

    def _show_calibration_failure(self, message: str) -> None:
        self.calibrate_button.setEnabled(True)
        self._show_latency()
        self.midi_status.setText(message)

    def _fill_midi_combos(self) -> None:
        """Puertos conectados ahora; la elección guardada se conserva aunque el aparato no esté enchufado."""
        try:
            inputs, outputs = list_ports()
        except CodedError as error:
            inputs, outputs = [], []
            self.midi_status.setText(error_text(error.info))
        for combo, saved, ports, first in (
            (self.midi_input_combo, self.settings.midi_input, inputs, (self.tr("Automatic (the only keyboard)"), AUTO_PORT)),
            (self.midi_output_combo, self.settings.midi_output, outputs, None),
        ):
            combo.addItem(self.tr("None"), NO_PORT)
            if first is not None:
                combo.insertItem(0, *first)
            names = list(dict.fromkeys(port_identity(name) for name in ports))
            for name in names:
                combo.addItem(name, name)
            if saved not in (AUTO_PORT, NO_PORT) and saved not in names:
                combo.addItem(self.tr("{port} (not connected)").format(port=saved), saved)
            combo.setCurrentIndex(max(0, combo.findData(saved)))
        self.midi_input_combo.setToolTip(self.tr("Your MIDI keyboard, used by the wait mode in the Practice panel."))
        self.midi_output_combo.setToolTip(self.tr("Where the hand you are not practicing is played and where the key "
                                                  "lights are sent, for example your digital piano. None sends nothing."))
        self.midi_guide_spin.setToolTip(self.tr("MIDI channel (1 to 16) on which your keyboard lights its keys. Check "
                                                "your keyboard manual: it depends on the brand and model."))
        enable_reset_on_right_click(self.midi_guide_spin, lambda: self.midi_guide_spin.setValue(DEFAULT_GUIDE_CHANNEL),
                                    str(DEFAULT_GUIDE_CHANNEL))

    def _build_parallel_controls(self) -> None:
        """Trabajos en paralelo: automático (por omisión) o manual con cupos de GPU y de CPU. Los cupos solo valen en
        manual; clic derecho vuelve cada control a su valor por omisión."""
        self.parallel_combo = QComboBox()
        for code in resource_budget.PARALLEL_MODES:
            self.parallel_combo.addItem("", code)
        self.parallel_combo.setCurrentIndex(self.parallel_combo.findData(self.settings.parallel_mode))
        on_language_change(self.parallel_combo, self._apply_parallel_labels)
        self._apply_parallel_labels()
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

    def _apply_parallel_labels(self) -> None:
        for index in range(self.parallel_combo.count()):
            self.parallel_combo.setItemText(
                index, settings_label(PARALLEL_LABELS[self.parallel_combo.itemData(index)]))

    def _device_tooltip(self) -> str:
        return self.tr("Transcription, beat tracking, separation and lyrics use the GPU when there is one "
                       "(NVIDIA, AMD, Intel or Apple). CPU only is slower but works on any computer.")

    def _apply_device_labels(self) -> None:
        for index in range(self.device_combo.count()):
            self.device_combo.setItemText(index, settings_label(DEVICE_LABELS[self.device_combo.itemData(index)]))

    def save(self) -> bool:
        """Guarda lo elegido; devuelve True si cambió el idioma (la ventana lo aplica al instante)."""
        language = self.language_combo.currentData()
        has_language_changed = language != self.settings.language
        self.settings.language = language
        self.settings.color_palette = self.palette_combo.currentData()
        self.settings.theme = self.theme_combo.currentData()
        self.settings.default_source = self.source_combo.currentData()
        self.settings.default_lookahead = self.lookahead_spin.value()
        self.settings.fullscreen_keyboard = self.fullscreen_combo.currentData()
        self.settings.transcription_device = self.device_combo.currentData()
        self.settings.parallel_mode = self.parallel_combo.currentData()
        self.settings.manual_gpu_jobs = self.manual_gpu_spin.value()
        self.settings.manual_cpu_jobs = self.manual_cpu_spin.value()
        self.settings.midi_input = self.midi_input_combo.currentData()
        self.settings.midi_output = self.midi_output_combo.currentData()
        self.settings.midi_guide_channel = self.midi_guide_spin.value()
        if self.audio_input is not None:
            self.settings.input_device = self.input_device_combo.currentData()
            self.settings.input_latency_ms = self.input_latency_ms
        self.settings.store.sync()
        self._save_library_folder()
        return has_language_changed

    def _save_library_folder(self) -> None:
        """Escribe la carpeta elegida en config.toml; las obras que ya existen se quedan donde están."""
        if self.library_folder == self._saved_library_folder or not self.library_row.isEnabled():
            return
        is_default = self.library_folder == locations.default_library_dir()
        locations.set_library_dir(None if is_default else self.library_folder)
        self.has_library_changed = True
