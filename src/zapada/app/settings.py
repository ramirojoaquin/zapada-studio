"""Global preferences (QSettings, organization "zapada"); also remembers the position and speed of each work and the
size of the parts of the view."""
from __future__ import annotations

import hashlib
import os
from collections.abc import Collection
from pathlib import Path

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QSettings

from zapada.app.i18n import DEFAULT_LANGUAGE_SETTING, language_choices
from zapada.app.player.pitch_speed import DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ, clamp_fine_cents, clamp_reference_hz
from zapada.app.startup import APPLICATION, HIGH_CONTRAST_KEY, LANGUAGE_KEY, ORGANIZATION, PALETTE_KEY, THEME_KEY
from zapada.app.ui import color_palettes, theme
from zapada.app.ui.bar_layout import BAR_LAYOUTS, DEFAULT_BAR_LAYOUT, BarLayout
from zapada.app.viewers.approach_cues import (
    CUE_MODES,
    DEFAULT_CUE_MODE,
    DEFAULT_CUE_SECONDS,
    CueMode,
    clamp_cue_seconds,
)
from zapada.app.viewers.voice.karaoke_style import COLOR_FIELDS, KaraokeStyle, style_field_names, style_with
from zapada.audio.audio_input import SYSTEM_DEFAULT_DEVICE
from zapada.audio.output_devices import AUTOMATIC_BUFFER, SYSTEM_DEFAULT, OutputSettings, valid_buffer
from zapada.runtime import device, engine_options, resource_budget
from zapada.separation.grouping import (
    DEFAULT_GROUPING,
    MAX_SPLIT_THRESHOLD_PERCENT,
    MIN_SPLIT_THRESHOLD_PERCENT,
    SPLIT_MODES,
    GroupingSettings,
    grouping_environment,
)
from zapada.works import library
from zapada.works.view_state import DEFAULT_LOOKAHEAD_SECONDS, STAGE_SIZE_COUNT, clamp_lookahead

SOURCE_CHOICES = ("auto", *tuple(library.NOTE_SOURCES))
FULLSCREEN_KEYBOARD_CHOICES = ("hidden", "overlay", "floating", "below")
UPDATE_MODE_KEY = "updates/mode"
CHECK_UPDATES_KEY = "updates/check_automatically"
INSTALL_UPDATES_KEY = "updates/install_automatically"
SKIPPED_VERSION_KEY = "updates/skipped_version"
OTHERS_SEPARATION_ON_CPU_KEY = "processing/others_separation_on_cpu"
OUTPUT_HOST_API_KEY = "audio/output_host_api"
OUTPUT_DEVICE_KEY = "audio/output_device"
OUTPUT_BUFFER_KEY = "audio/output_buffer_frames"
# The date of the CHiAKi voice terms the person accepted (zapada.runtime.addons.TERMS_DATES): newer terms ask again.
SINGING_TERMS_KEY = "singing/accepted_terms"
FULLSCREEN_KEYBOARD_LABELS = {
    "hidden": QT_TRANSLATE_NOOP("Settings", "Hidden"),
    "overlay": QT_TRANSLATE_NOOP("Settings", "Over the video keys"),
    "floating": QT_TRANSLATE_NOOP("Settings", "Floating panel"),
    "below": QT_TRANSLATE_NOOP("Settings", "Below the video"),
}


def settings_label(text: str) -> str:
    return QCoreApplication.translate("Settings", text)


def work_key(root: Path) -> str:
    return hashlib.sha1(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:16]


class AppSettings:
    """Typed reads and writes over QSettings; invalid values fall back to the default."""

    def __init__(self, store: QSettings | None = None) -> None:
        self.store = store or QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, ORGANIZATION,
                                        APPLICATION)
        self._total_vram_mb: int | None = None

    def _text(self, key: str, default: str, choices: Collection[str]) -> str:
        value = str(self.store.value(key, default))
        return value if value in choices else default

    def _flag(self, key: str, default: bool = False) -> bool:
        return str(self.store.value(key, "true" if default else "false")).lower() == "true"

    def _set_flag(self, key: str, value: bool) -> None:
        self.store.setValue(key, "true" if value else "false")

    def _float(self, key: str, default: float) -> float:
        try:
            return float(self.store.value(key, default))
        except (TypeError, ValueError):
            return default

    @property
    def language(self) -> str:
        return self._text(LANGUAGE_KEY, DEFAULT_LANGUAGE_SETTING, language_choices())

    @language.setter
    def language(self, value: str) -> None:
        self.store.setValue(LANGUAGE_KEY, value)

    @property
    def color_palette(self) -> str:
        """Palette of the data colors (hands, tracks, instruments): `standard` or `colorblind` (Okabe-Ito)."""
        return self._text(PALETTE_KEY, color_palettes.STANDARD, color_palettes.PALETTE_NAMES)

    @color_palette.setter
    def color_palette(self, value: str) -> None:
        self.store.setValue(PALETTE_KEY, value)

    @property
    def high_contrast(self) -> bool:
        """Whether the high contrast variant of the theme (and of the notes outlines) is on, for low vision."""
        return self._flag(HIGH_CONTRAST_KEY)

    @high_contrast.setter
    def high_contrast(self, value: bool) -> None:
        self._set_flag(HIGH_CONTRAST_KEY, value)

    @property
    def theme(self) -> str:
        """The interface theme (theme.THEME_CHOICES); by default it follows the system."""
        return self._text(THEME_KEY, theme.SYSTEM, theme.THEME_CHOICES)

    @theme.setter
    def theme(self, value: str) -> None:
        self.store.setValue(THEME_KEY, value)

    @property
    def default_source(self) -> str:
        return self._text("view/default_source", "auto", SOURCE_CHOICES)

    @default_source.setter
    def default_source(self, value: str) -> None:
        self.store.setValue("view/default_source", value)

    @property
    def transcription_device(self) -> str:
        """Processor for transcription and beat tracking: `auto` (GPU if available) or `cpu`."""
        return self._text("processing/device", device.AUTO, device.SETTING_CHOICES)

    @transcription_device.setter
    def transcription_device(self, value: str) -> None:
        self.store.setValue("processing/device", value)

    @property
    def parallel_mode(self) -> str:
        """Parallel jobs: `automatic` (by free VRAM, RAM and cores) or `manual` (fixed slots)."""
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
    def is_on_cpu(self) -> bool:
        """Whether the engines will run on the processor: no GPU the installed engine can use, or "CPU only"."""
        return device.resolves_to_cpu(device.merge_preference(self.transcription_device), device.has_gpu_driver())

    @property
    def is_others_separation_on_cpu(self) -> bool:
        """The person's choice for imports on the processor: split "other" right away (true) or leave it on demand
        (false, the default: on the processor it is the longest step)."""
        return self._flag(OTHERS_SEPARATION_ON_CPU_KEY)

    @is_others_separation_on_cpu.setter
    def is_others_separation_on_cpu(self, value: bool) -> None:
        self._set_flag(OTHERS_SEPARATION_ON_CPU_KEY, value)

    @property
    def accepted_singing_terms(self) -> str:
        """The date of the synthetic voice terms the person accepted; empty until they do."""
        return str(self.store.value(SINGING_TERMS_KEY, ""))

    @accepted_singing_terms.setter
    def accepted_singing_terms(self, date: str) -> None:
        self.store.setValue(SINGING_TERMS_KEY, date)

    @property
    def is_others_separation_at_import(self) -> bool:
        """Whether an import splits "other" into its instruments right away: always with a GPU, and on the processor
        as the person chose (`is_others_separation_on_cpu`)."""
        return not self.is_on_cpu or self.is_others_separation_on_cpu

    @property
    def separation_quality(self) -> str:
        """Overlap passes of the separation models (`engine_options.QUALITY_CHOICES`): until the person chooses, the
        maximum with a GPU that has room for it and the fast one on the processor or on a small card."""
        return self._text("processing/separation_quality", self.default_separation_quality,
                          engine_options.QUALITY_CHOICES)

    @separation_quality.setter
    def separation_quality(self, value: str) -> None:
        self.store.setValue("processing/separation_quality", value)

    @property
    def default_separation_quality(self) -> str:
        """What the quality is until the person chooses: by the card's total VRAM (read once per run of the app)."""
        if self._total_vram_mb is None and not self.is_on_cpu:
            reading = resource_budget.read_vram_mb()
            self._total_vram_mb = reading[1] if reading is not None else 0
        return engine_options.default_quality(self.is_on_cpu, self._total_vram_mb or None)

    @property
    def cpu_thread_limit(self) -> int:
        """The most CPU threads the engines may use; 0 (the default) leaves the choice to the engines."""
        try:
            return max(0, min(len(device.available_cpus()), int(self.store.value("processing/cpu_thread_limit", 0))))
        except (TypeError, ValueError):
            return 0

    @cpu_thread_limit.setter
    def cpu_thread_limit(self, value: int) -> None:
        self.store.setValue("processing/cpu_thread_limit", int(value))

    @property
    def split_threshold_percent(self) -> int:
        """How much of a family's sound its instruments must explain for the family to be split into them."""
        try:
            percent = int(self.store.value("tracks/split_threshold_percent", DEFAULT_GROUPING.split_threshold_percent))
        except (TypeError, ValueError):
            return DEFAULT_GROUPING.split_threshold_percent
        return max(MIN_SPLIT_THRESHOLD_PERCENT, min(MAX_SPLIT_THRESHOLD_PERCENT, percent))

    @split_threshold_percent.setter
    def split_threshold_percent(self, value: int) -> None:
        self.store.setValue("tracks/split_threshold_percent", int(value))

    @property
    def split_mode(self) -> str:
        """What the app does when the rule would split a family: split it, ask once per work or keep it together."""
        return self._text("tracks/split_mode", DEFAULT_GROUPING.split_mode, SPLIT_MODES)

    @split_mode.setter
    def split_mode(self, value: str) -> None:
        self.store.setValue("tracks/split_mode", value)

    @property
    def grouping(self) -> GroupingSettings:
        return GroupingSettings(self.split_threshold_percent, self.split_mode)

    def publish_grouping(self) -> None:
        """Puts the grouping settings in this process's environment, where the readers of the track tree that are not
        given them look for them (`grouping.read_grouping_settings`), as the engine processes do."""
        os.environ.update(grouping_environment(self.grouping))

    @property
    def engine_environment(self) -> dict[str, str]:
        """What the engine processes receive for the quality, resource and grouping options."""
        return {**engine_options.build_environment(self.separation_quality, self.cpu_thread_limit or None),
                **grouping_environment(self.grouping)}

    @property
    def is_no_gpu_notice_seen(self) -> bool:
        """Whether the person was already told that the engines run on the processor (once, not every start)."""
        return self._flag("notices/no_gpu_seen")

    @is_no_gpu_notice_seen.setter
    def is_no_gpu_notice_seen(self, value: bool) -> None:
        self._set_flag("notices/no_gpu_seen", value)

    @property
    def is_roll_help_seen(self) -> bool:
        """Whether the person already pointed at a note of a roll: its first time hint is shown until then."""
        return self._flag("notices/roll_help_seen")

    @is_roll_help_seen.setter
    def is_roll_help_seen(self, value: bool) -> None:
        self._set_flag("notices/roll_help_seen", value)

    @property
    def default_lookahead(self) -> float:
        return clamp_lookahead(self._float("view/default_lookahead", DEFAULT_LOOKAHEAD_SECONDS))

    @default_lookahead.setter
    def default_lookahead(self, value: float) -> None:
        self.store.setValue("view/default_lookahead", clamp_lookahead(value))

    @property
    def bar_layout(self) -> BarLayout:
        """The layout of the viewer bars: Automatic (by the size of each viewer) or one of the 3 fixed ones."""
        choices = [layout.value for layout in BAR_LAYOUTS]
        return BarLayout(self._text("view/bar_layout", DEFAULT_BAR_LAYOUT.value, choices))

    @bar_layout.setter
    def bar_layout(self, value: BarLayout | str) -> None:
        self.store.setValue("view/bar_layout", BarLayout(value).value)

    @property
    def anticipation(self) -> str:
        """How the drawings of the instruments announce the next note: off (Upcoming off), fade in or closing ring."""
        return self._text("view/anticipation", DEFAULT_CUE_MODE.value, [mode.value for mode in CUE_MODES])

    @anticipation.setter
    def anticipation(self, value: str) -> None:
        self.store.setValue("view/anticipation", CueMode(value).value)

    @property
    def anticipation_seconds(self) -> float:
        """How many seconds before it sounds the next note is announced."""
        return clamp_cue_seconds(self._float("view/anticipation_seconds", DEFAULT_CUE_SECONDS))

    @anticipation_seconds.setter
    def anticipation_seconds(self, value: float) -> None:
        self.store.setValue("view/anticipation_seconds", clamp_cue_seconds(value))

    @property
    def fullscreen_keyboard(self) -> str:
        return self._text("view/fullscreen_keyboard", "floating", FULLSCREEN_KEYBOARD_CHOICES)

    @fullscreen_keyboard.setter
    def fullscreen_keyboard(self, value: str) -> None:
        self.store.setValue("view/fullscreen_keyboard", value)

    @property
    def floating_keyboard_geometry(self) -> tuple[float, float, float, float] | None:
        """Position and size of the floating keyboard as fractions of the screen (x, y, width, height)."""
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

    @property
    def is_window_maximized(self) -> bool:
        """Whether the main window opens maximized (the first launch does)."""
        return self._flag("window/is_maximized", True)

    @is_window_maximized.setter
    def is_window_maximized(self, value: bool) -> None:
        self._set_flag("window/is_maximized", value)

    @property
    def window_geometry(self) -> tuple[int, int, int, int] | None:
        """Position and size (x, y, width, height) of the main window when not maximized; None before the first save."""
        raw = self.store.value("window/geometry", [])
        try:
            values = tuple(int(value) for value in (raw if isinstance(raw, list) else [raw]))
        except (TypeError, ValueError):
            return None
        if len(values) != 4 or values[2] <= 0 or values[3] <= 0:
            return None
        return values

    @window_geometry.setter
    def window_geometry(self, value: tuple[int, int, int, int]) -> None:
        self.store.setValue("window/geometry", [int(part) for part in value])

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
    def multitrack_header_width(self) -> int:
        """The width the person gave the track headers of the multitrack; 0 while the width fits the names."""
        return max(0, int(self._float("layout/multitrack_headers", 0)))

    @multitrack_header_width.setter
    def multitrack_header_width(self, value: int) -> None:
        self.store.setValue("layout/multitrack_headers", int(value))

    @property
    def is_sidebar_collapsed(self) -> bool:
        return self._flag("layout/sidebar_collapsed")

    @is_sidebar_collapsed.setter
    def is_sidebar_collapsed(self, value: bool) -> None:
        self._set_flag("layout/sidebar_collapsed", value)

    @property
    def sidebar_page(self) -> str:
        return str(self.store.value("layout/sidebar_page", "tracks"))

    @sidebar_page.setter
    def sidebar_page(self, value: str) -> None:
        self.store.setValue("layout/sidebar_page", value)

    @property
    def library_sort(self) -> str:
        """How the library orders its works (one of `library.SORT_KEYS`); the last added first by default."""
        return self._text("library/sort", library.DEFAULT_SORT, library.SORT_KEYS)

    @library_sort.setter
    def library_sort(self, value: str) -> None:
        self.store.setValue("library/sort", value)

    @property
    def has_sidebar_page(self) -> bool:
        """Whether the user already picked a bar section by hand (otherwise the default applies: Tracks)."""
        return self.store.contains("layout/sidebar_page")

    def work_position(self, root: Path) -> float:
        return max(0.0, self._float(f"works/{work_key(root)}/position", 0.0))

    def work_speed(self, root: Path) -> int:
        return int(self._float(f"works/{work_key(root)}/speed", 100))

    def is_work_coupled(self, root: Path) -> bool:
        """Whether the work is played with pitch and tempo linked."""
        return self._flag(f"works/{work_key(root)}/coupled")

    def set_work_state(self, root: Path, position: float, speed: int, is_coupled: bool = False) -> None:
        key = work_key(root)
        self._set_flag(f"works/{key}/coupled", is_coupled)
        self.store.setValue(f"works/{key}/position", round(float(position), 2))
        self.store.setValue(f"works/{key}/speed", int(speed))

    def work_fine_cents(self, root: Path) -> int:
        """Fine tuning of the work in cents (-50 to +50); 0 if it was never touched."""
        return clamp_fine_cents(self._float(f"works/{work_key(root)}/fine_cents", DEFAULT_FINE_CENTS))

    def work_reference_hz(self, root: Path) -> int:
        """The work's, in Hz (415 to 466); 440 if it was never touched."""
        return clamp_reference_hz(self._float(f"works/{work_key(root)}/reference_hz", DEFAULT_REFERENCE_HZ))

    def set_work_tuning(self, root: Path, fine_cents: int, reference_hz: int) -> None:
        key = work_key(root)
        self.store.setValue(f"works/{key}/fine_cents", int(fine_cents))
        self.store.setValue(f"works/{key}/reference_hz", int(reference_hz))

    @property
    def input_device(self) -> str:
        """Input microphone: empty (the system one) or the device name."""
        return str(self.store.value("audio/input_device", SYSTEM_DEFAULT_DEVICE))

    @input_device.setter
    def input_device(self, value: str) -> None:
        self.store.setValue("audio/input_device", value)

    @property
    def audio_output(self) -> OutputSettings:
        """The mixer's output (Settings > Audio): driver, device and buffer; empty texts are the system's default and
        a buffer that is not one of the choices is Automatic."""
        return OutputSettings(str(self.store.value(OUTPUT_HOST_API_KEY, SYSTEM_DEFAULT)),
                              str(self.store.value(OUTPUT_DEVICE_KEY, SYSTEM_DEFAULT)),
                              valid_buffer(self.store.value(OUTPUT_BUFFER_KEY, AUTOMATIC_BUFFER)))

    @audio_output.setter
    def audio_output(self, value: OutputSettings) -> None:
        self.store.setValue(OUTPUT_HOST_API_KEY, value.host_api)
        self.store.setValue(OUTPUT_DEVICE_KEY, value.device)
        self.store.setValue(OUTPUT_BUFFER_KEY, value.buffer_frames)

    @property
    def input_latency_ms(self) -> float:
        """Input latency measured in the calibration (ms); 0 if it was not calibrated."""
        return max(0.0, self._float("audio/input_latency_ms", 0.0))

    @input_latency_ms.setter
    def input_latency_ms(self, value: float) -> None:
        self.store.setValue("audio/input_latency_ms", round(float(value), 1))

    @property
    def tuner_reference_hz(self) -> int:
        """The tuner's reference, in Hz (415 to 466)."""
        return clamp_reference_hz(self._float("tuner/reference_hz", DEFAULT_REFERENCE_HZ))

    @tuner_reference_hz.setter
    def tuner_reference_hz(self, value: int) -> None:
        self.store.setValue("tuner/reference_hz", clamp_reference_hz(value))

    @property
    def tuner_instrument(self) -> str:
        """Tuner instrument: empty (chromatic) or the sheet id."""
        return str(self.store.value("tuner/instrument", ""))

    @tuner_instrument.setter
    def tuner_instrument(self, value: str) -> None:
        self.store.setValue("tuner/instrument", value)

    def last_folder(self, kind: str) -> str:
        """The last folder a file dialog of that kind used (`folders/<kind>`); empty if none was remembered."""
        return str(self.store.value(f"folders/{kind}", ""))

    def set_last_folder(self, kind: str, folder: str) -> None:
        self.store.setValue(f"folders/{kind}", folder)

    def forget_work(self, root: Path) -> None:
        """Deletes what was remembered about the work (position, speed, pitch and tempo mode, and tuning)."""
        self.store.remove(f"works/{work_key(root)}")

    @property
    def is_update_check_automatic(self) -> bool:
        """Whether the installed app looks for new releases by itself (when it starts and once a day); it only checks,
        never downloads. On unless the person turned it off (or chose Off in the old three-way "Updates" setting)."""
        if self.store.contains(CHECK_UPDATES_KEY):
            return self._flag(CHECK_UPDATES_KEY)
        return str(self.store.value(UPDATE_MODE_KEY, "")) != "off"

    @is_update_check_automatic.setter
    def is_update_check_automatic(self, value: bool) -> None:
        self._set_flag(CHECK_UPDATES_KEY, value)

    @property
    def is_update_install_automatic(self) -> bool:
        """Whether a new release is downloaded and installed in the background without asking. Off by default."""
        return self._flag(INSTALL_UPDATES_KEY)

    @is_update_install_automatic.setter
    def is_update_install_automatic(self, value: bool) -> None:
        self._set_flag(INSTALL_UPDATES_KEY, value)

    @property
    def skipped_version(self) -> str:
        """The release the person chose "Skip this version" for; empty if none. Later releases ask again."""
        return str(self.store.value(SKIPPED_VERSION_KEY, ""))

    @skipped_version.setter
    def skipped_version(self, value: str) -> None:
        self.store.setValue(SKIPPED_VERSION_KEY, value)

    @property
    def is_jobs_visible(self) -> bool:
        return self._flag("view/jobs_visible")

    @is_jobs_visible.setter
    def is_jobs_visible(self, value: bool) -> None:
        self._set_flag("view/jobs_visible", value)

    @property
    def jobs_height(self) -> int:
        """Height of the jobs panel in logical pixels; 0 if it was not adjusted yet."""
        return max(0, int(self._float("view/jobs_height", 0)))

    @jobs_height.setter
    def jobs_height(self, value: int) -> None:
        self.store.setValue("view/jobs_height", int(value))

    @property
    def karaoke_style(self) -> KaraokeStyle:
        """The karaoke look; an out-of-range value is clamped to the range and an invalid one goes back to
        the factory value."""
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
