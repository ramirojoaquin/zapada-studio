"""Barra de transporte: progreso con marcadores, botones de reproducción, tiempo, velocidad, transposición,
loop A-B, qué se escucha y volumen. En pantalla completa flota sobre el video."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QMenu, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from zapada.app.player.clock import PlaybackClock
from zapada.app.player.controller import DEFAULT_SPEED_PERCENT, DEFAULT_TRANSPOSE_SEMITONES, DEFAULT_VOLUME_PERCENT
from zapada.app.player.listening import DEFAULT_LISTENING_MODE, ListeningMode, listening_label
from zapada.app.player.practice_tools import PracticeTools
from zapada.app.player.timeline import TimelineWidget
from zapada.app.player.tuning_control import TuningControl
from zapada.app.settings import FULLSCREEN_KEYBOARD_CHOICES, FULLSCREEN_KEYBOARD_LABELS, settings_label
from zapada.app.shortcuts import SHORTCUTS_BY_ID, display_keys, tooltip_for
from zapada.app.ui import theme
from zapada.app.ui.compact_bar import CompactBar
from zapada.app.ui.controls import (
    ChipButton,
    IconButton,
    PlayButton,
    SegmentedControl,
    SpeedControl,
    Stepper,
    VolumeControl,
)
from zapada.app.ui.live_text import bind_text, bind_tooltip, on_language_change, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click

PRACTICE_LEVELS = 2
COMPACT_LEVELS = 7 + PRACTICE_LEVELS + 1


def fullscreen_keyboard_label(code: str) -> str:
    return settings_label(FULLSCREEN_KEYBOARD_LABELS[code])


def format_precise_time(seconds: float) -> str:
    minutes, remainder = divmod(max(0.0, seconds), 60)
    return f"{int(minutes)}:{remainder:04.1f}"


def shortcut_tip(action_id: str) -> str:
    return tooltip_for(SHORTCUTS_BY_ID[action_id])


def format_transpose(semitones: int) -> str:
    return f"+{semitones}" if semitones > 0 else str(semitones)


class TransportBar(CompactBar):
    seek_relative_requested = Signal(float)
    frame_step_requested = Signal(int)
    play_toggled = Signal()
    speed_requested = Signal(int)
    transpose_step_requested = Signal(int)
    transpose_reset_requested = Signal()
    fine_tuning_requested = Signal(int, int)
    coupling_requested = Signal(bool)
    loop_start_requested = Signal()
    loop_end_requested = Signal()
    loop_clear_requested = Signal()
    listening_requested = Signal(object)
    keyboard_placement_requested = Signal(str)
    tuner_requested = Signal()

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TransportBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.clock = clock
        self.timeline = TimelineWidget(clock)
        self.back_button = IconButton("ph.arrow-counter-clockwise", lambda: shortcut_tip("seek_back_5"))
        self.frame_back_button = IconButton("ph.caret-left", lambda: shortcut_tip("frame_back"))
        self.play_button = PlayButton()
        bind_tooltip(self.play_button, lambda: shortcut_tip("play_pause"))
        self.frame_forward_button = IconButton("ph.caret-right", lambda: shortcut_tip("frame_forward"))
        self.forward_button = IconButton("ph.arrow-clockwise", lambda: shortcut_tip("seek_forward_5"))
        self.time_label = QLabel("0:00.0 / 0:00.0")
        self.time_label.setObjectName("Time")
        self.time_label.setFont(theme.tabular_font(theme.FONT_SIZE))
        self.time_label.setMinimumWidth(124)
        self.speed_control = SpeedControl(lambda: translate("TransportBar", "Playback speed  ([ and ], \\ resets)"))
        self.transpose_stepper = Stepper(lambda: shortcut_tip("transpose_down"), lambda: shortcut_tip("transpose_up"))
        self.transpose_stepper.set_caption(lambda: self.tr("Transpose"))
        self.is_coupled = False
        bind_tooltip(self.transpose_stepper, self._transpose_tooltip)
        self.couple_button = IconButton("ph.link", self._couple_tooltip, is_checkable=True)
        self.transpose_stepper.set_value_text(format_transpose(DEFAULT_TRANSPOSE_SEMITONES), True)
        self.tuning_control = TuningControl()
        self.practice_tools = PracticeTools()
        self.loop_a_button = ChipButton("A", "", lambda: self.tr("Set loop start here  (L)"), True)
        self.loop_b_button = ChipButton("B", "", lambda: self.tr("Set loop end here  (L)"), True)
        self.loop_clear_button = IconButton("ph.x", lambda: shortcut_tip("clear_loop"))
        self.loop_label = QLabel()
        self.loop_label.setObjectName("Caption")
        self.listening = SegmentedControl()
        for mode in ListeningMode:
            self.listening.add_option(mode.value, lambda mode=mode: listening_label(mode),
                                      lambda: shortcut_tip("cycle_listening"))
        self.listening.set_current(DEFAULT_LISTENING_MODE.value)
        self.volume = VolumeControl(lambda: shortcut_tip("toggle_mute"))
        self.keyboard_button = ChipButton("", "painted.keyboard")
        self.keyboard_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.keyboard_menu = QMenu(self.keyboard_button)
        self.keyboard_actions = QActionGroup(self)
        self.keyboard_actions.setExclusive(True)
        for code in FULLSCREEN_KEYBOARD_CHOICES:
            action = QAction(self.keyboard_menu)
            bind_text(action, lambda code=code: fullscreen_keyboard_label(code))
            action.setCheckable(True)
            action.setData(code)
            self.keyboard_actions.addAction(action)
            self.keyboard_menu.addAction(action)
        self.keyboard_button.setMenu(self.keyboard_menu)
        self.keyboard_button.hide()
        self._enable_resets()
        self.loop_caption = QLabel()
        bind_text(self.loop_caption, lambda: self.tr("Loop"))
        self.loop_caption.setObjectName("Caption")
        self.keyboard_placement = ""
        self._build_layout()
        self._connect()
        self.set_loop(None, None)
        self.refresh_compact_minimum()
        on_language_change(self, self._retranslate)

    def _retranslate(self) -> None:
        """Los textos cambian de largo con el idioma: el mínimo de la barra se calcula de nuevo."""
        if self.keyboard_placement:
            self.set_keyboard_placement(self.keyboard_placement)
        else:
            self.refresh_compact_minimum()

    def _transpose_tooltip(self) -> str:
        if self.is_coupled:
            return self.tr("Transpose in semitones; the tempo follows the pitch, like a turntable. Ctrl+0 removes it.")
        return self.tr("Transpose in semitones; the tempo does not change. Ctrl+0 removes it.")

    def _couple_tooltip(self) -> str:
        if self.is_coupled:
            return self.tr("Pitch and tempo coupled: each semitone also changes the speed, with no artifacts. "
                           "Click to set them apart again.")
        return self.tr("Couple pitch and tempo, like a turntable: transposing also changes the speed, "
                       "with no artifacts. Click to couple them.")

    def _locked_speed_tooltip(self) -> str:
        return self.tr("The speed follows the transposition while pitch and tempo are coupled. "
                       "Uncouple them to set it freely.")

    def _enable_resets(self) -> None:
        """Clic derecho en velocidad, transposición, qué se escucha y volumen los devuelve a su valor por omisión."""
        enable_reset_on_right_click(
            self.speed_control, lambda: self.speed_requested.emit(DEFAULT_SPEED_PERCENT), f"{DEFAULT_SPEED_PERCENT}%")
        enable_reset_on_right_click(
            self.transpose_stepper, self.transpose_reset_requested.emit, format_transpose(DEFAULT_TRANSPOSE_SEMITONES))
        enable_reset_on_right_click(
            self.listening, lambda: self.listening.choose(DEFAULT_LISTENING_MODE.value),
            lambda: listening_label(DEFAULT_LISTENING_MODE))
        enable_reset_on_right_click(
            self.volume, lambda: self.volume.slider.setValue(DEFAULT_VOLUME_PERCENT), f"{DEFAULT_VOLUME_PERCENT}%")

    def _build_layout(self) -> None:
        playback = QHBoxLayout()
        playback.setSpacing(theme.SPACE_1)
        for widget in (self.back_button, self.frame_back_button):
            playback.addWidget(widget)
        playback.addSpacing(theme.SPACE_1)
        playback.addWidget(self.play_button)
        playback.addSpacing(theme.SPACE_1)
        for widget in (self.frame_forward_button, self.forward_button):
            playback.addWidget(widget)
        playback.addSpacing(theme.SPACE_3)
        playback.addWidget(self.time_label)
        loop = self.loop_row = QHBoxLayout()
        loop.setSpacing(theme.SPACE_1)
        loop.addWidget(self.loop_caption)
        loop.addWidget(self.loop_a_button)
        loop.addWidget(self.loop_b_button)
        loop.addWidget(self.loop_clear_button)
        loop.addWidget(self.loop_label)
        row = self.controls_row = QHBoxLayout()
        row.setContentsMargins(theme.SPACE_3, 0, theme.SPACE_3, 0)
        row.setSpacing(theme.SPACE_4)
        row.addLayout(playback)
        row.addStretch(1)
        row.addWidget(self.speed_control)
        transpose = self.transpose_row = QHBoxLayout()
        transpose.setSpacing(0)
        transpose.addWidget(self.transpose_stepper)
        transpose.addWidget(self.couple_button)
        transpose.addWidget(self.tuning_control)
        row.addLayout(transpose)
        row.addWidget(self.practice_tools)
        row.addLayout(loop)
        row.addStretch(1)
        row.addWidget(self.listening)
        row.addWidget(self.volume)
        row.addWidget(self.keyboard_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_1, 0, theme.SPACE_1, theme.SPACE_2)
        layout.setSpacing(0)
        layout.addWidget(self.timeline)
        layout.addLayout(row)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _connect(self) -> None:
        self.back_button.clicked.connect(lambda: self.seek_relative_requested.emit(-5.0))
        self.forward_button.clicked.connect(lambda: self.seek_relative_requested.emit(5.0))
        self.frame_back_button.clicked.connect(lambda: self.frame_step_requested.emit(-1))
        self.frame_forward_button.clicked.connect(lambda: self.frame_step_requested.emit(1))
        self.play_button.clicked.connect(self.play_toggled)
        self.speed_control.speed_requested.connect(self.speed_requested)
        self.keyboard_actions.triggered.connect(lambda action: self.keyboard_placement_requested.emit(action.data()))
        self.transpose_stepper.step_requested.connect(self.transpose_step_requested)
        self.couple_button.clicked.connect(self.coupling_requested)
        self.tuning_control.tuning_requested.connect(self.fine_tuning_requested)
        self.practice_tools.tuner_requested.connect(self.tuner_requested)
        self.loop_a_button.clicked.connect(self._on_loop_a)
        self.loop_b_button.clicked.connect(self._on_loop_b)
        self.loop_clear_button.clicked.connect(self.loop_clear_requested)
        self.listening.selected.connect(lambda key: self.listening_requested.emit(ListeningMode(key)))

    def _on_loop_a(self) -> None:
        self.loop_start_requested.emit()

    def _on_loop_b(self) -> None:
        self.loop_end_requested.emit()

    def update_time(self) -> None:
        self.time_label.setText(f"{format_precise_time(self.clock.now())} / {format_precise_time(self.clock.duration)}")
        self.timeline.refresh_playhead()

    def set_playing(self, is_playing: bool) -> None:
        self.play_button.set_playing(is_playing)

    def set_speed(self, percent: int) -> None:
        self.speed_control.set_speed(percent)

    def set_coupled(self, is_coupled: bool) -> None:
        """Acoplada, la velocidad queda bloqueada: la gobierna la transposición."""
        self.is_coupled = is_coupled
        self.couple_button.setChecked(is_coupled)
        self.speed_control.set_locked(is_coupled, self._locked_speed_tooltip)
        self.couple_button.setToolTip(self._couple_tooltip())
        self.transpose_stepper.setToolTip(self._transpose_tooltip())

    def set_transpose(self, semitones: int) -> None:
        self.transpose_stepper.set_value_text(format_transpose(semitones), semitones == 0)

    def set_fine_tuning(self, cents: int, reference_hz: int) -> None:
        self.tuning_control.set_tuning(cents, reference_hz)
        self.refresh_compact_minimum()

    def set_listening(self, mode: ListeningMode) -> None:
        self.listening.set_current(mode.value)

    def set_loop(self, start: float | None, end: float | None) -> None:
        self.loop_a_button.setChecked(start is not None)
        self.loop_b_button.setChecked(end is not None)
        self.loop_clear_button.setEnabled(start is not None)
        if start is None:
            self.loop_label.setText("")
        elif end is None:
            self.loop_label.setText(format_precise_time(start))
        else:
            self.loop_label.setText(f"{format_precise_time(start)}  {format_precise_time(end)}")
        loop_range = (start, end) if start is not None and end is not None else None
        self.timeline.set_loop_range(loop_range, start)

    def set_keyboard_placement(self, code: str) -> None:
        self.keyboard_placement = code
        for action in self.keyboard_actions.actions():
            action.setChecked(action.data() == code)
        keys = display_keys(SHORTCUTS_BY_ID["cycle_keyboard_placement"])
        self.keyboard_button.setText(self.tr("Piano: {placement} \u25be").format(
            placement=fullscreen_keyboard_label(code)))
        self.keyboard_button.setToolTip(self.tr("Keyboard in fullscreen: {placement}  ({keys})").format(
            placement=fullscreen_keyboard_label(code), keys=keys))
        self.refresh_compact_minimum()

    def set_overlay(self, is_overlay: bool) -> None:
        """En pantalla completa aparece el control del teclado (con rótulo, nunca se compacta); la barra se reacomoda a su nuevo ancho."""
        self.setProperty("overlay", is_overlay)
        self.keyboard_button.setVisible(is_overlay)
        self.style().unpolish(self)
        self.style().polish(self)
        self.refresh_compact_minimum()

    def compact_level_count(self) -> int:
        return COMPACT_LEVELS

    def compact_row(self) -> QLayout:
        return self.controls_row

    def apply_compact_level(self, level: int) -> None:
        """Compacta por niveles: rótulos de las herramientas de tocar, rótulos, volumen, deslizador corto, saltos de
        cuadro, sin deslizador, sin saltos de 5 s, herramientas de tocar en un menú."""
        # Los primeros niveles solo sacan rótulos de las herramientas de tocar; después, lo de siempre (`base`) y, al
        # final, las herramientas de tocar pasan a un menú.
        base = max(0, level - PRACTICE_LEVELS)
        self.practice_tools.set_label_level(min(level, 2))
        self.loop_caption.setVisible(base < 1)
        self.tuning_control.set_short_text(base >= 5)
        self.tuning_control.set_text_visible(base < 2)
        self.transpose_stepper.caption_label.setVisible(base < 1)
        self.loop_label.setVisible(base < 1)
        self.volume.slider.setVisible(base < 2)
        density = 0 if base < 2 else 1 if base < 4 else 2
        # En pantalla completa la velocidad conserva el deslizador y los botones - y +: se compacta lo demás.
        self.speed_control.set_density(min(density, 1) if self.property("overlay") else density)
        self.controls_row.setSpacing(theme.SPACE_4 if base < 4 else theme.SPACE_2 if base < 6 else 0)
        self.practice_tools.set_tight(base >= 6)
        self.practice_tools.set_collapsed(base >= 7)
        self.frame_back_button.setVisible(base < 3)
        self.frame_forward_button.setVisible(base < 3)
        self.back_button.setVisible(base < 5)
        self.forward_button.setVisible(base < 5)
