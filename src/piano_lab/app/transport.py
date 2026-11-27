"""Barra de transporte: progreso con marcadores, botones de reproducción, tiempo, velocidad, transposición,
loop A-B, qué se escucha y volumen. En pantalla completa flota sobre el video."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from piano_lab.app import theme
from piano_lab.app.clock import PlaybackClock
from piano_lab.app.controls import ChipButton, IconButton, PlayButton, SegmentedControl, SpeedButton, Stepper, VolumeControl
from piano_lab.app.player import ListeningMode, listening_label
from piano_lab.app.shortcuts import SHORTCUTS_BY_ID, tooltip_for
from piano_lab.app.timeline import TimelineWidget


def format_precise_time(seconds: float) -> str:
    minutes, remainder = divmod(max(0.0, seconds), 60)
    return f"{int(minutes)}:{remainder:04.1f}"


def shortcut_tip(action_id: str) -> str:
    return tooltip_for(SHORTCUTS_BY_ID[action_id])


def format_transpose(semitones: int) -> str:
    return f"+{semitones}" if semitones > 0 else str(semitones)


class TransportBar(QFrame):
    seek_relative_requested = Signal(float)
    frame_step_requested = Signal(int)
    play_toggled = Signal()
    speed_requested = Signal(int)
    transpose_step_requested = Signal(int)
    loop_start_requested = Signal()
    loop_end_requested = Signal()
    loop_clear_requested = Signal()
    listening_requested = Signal(object)

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TransportBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.clock = clock
        self.timeline = TimelineWidget(clock)
        self.back_button = IconButton("ph.arrow-counter-clockwise", shortcut_tip("seek_back_5"))
        self.frame_back_button = IconButton("ph.caret-left", shortcut_tip("frame_back"))
        self.play_button = PlayButton()
        self.play_button.setToolTip(shortcut_tip("play_pause"))
        self.frame_forward_button = IconButton("ph.caret-right", shortcut_tip("frame_forward"))
        self.forward_button = IconButton("ph.arrow-clockwise", shortcut_tip("seek_forward_5"))
        self.time_label = QLabel("0:00.0 / 0:00.0")
        self.time_label.setObjectName("Time")
        self.time_label.setFont(theme.tabular_font(theme.FONT_SIZE))
        self.time_label.setMinimumWidth(124)
        self.speed_button = SpeedButton(self.tr("Playback speed  ([ and ], \\ resets)"))
        self.transpose_stepper = Stepper(shortcut_tip("transpose_down"), shortcut_tip("transpose_up"))
        self.transpose_stepper.set_caption(self.tr("Transpose"))
        self.transpose_stepper.setToolTip(self.tr("Transpose in semitones; the tempo does not change. "
                                                  "Ctrl+0 removes it."))
        self.transpose_stepper.set_value_text("0", True)
        self.loop_a_button = ChipButton("A", "", self.tr("Set loop start here  (L)"), True)
        self.loop_b_button = ChipButton("B", "", self.tr("Set loop end here  (L)"), True)
        self.loop_clear_button = IconButton("ph.x", shortcut_tip("clear_loop"))
        self.loop_label = QLabel()
        self.loop_label.setObjectName("Caption")
        self.listening = SegmentedControl()
        for mode in ListeningMode:
            self.listening.add_option(mode.value, listening_label(mode), shortcut_tip("cycle_listening"))
        self.listening.set_current(ListeningMode.ORIGINAL.value)
        self.volume = VolumeControl(shortcut_tip("toggle_mute"))
        self._build_layout()
        self._connect()
        self.set_loop(None, None)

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
        loop = QHBoxLayout()
        loop.setSpacing(theme.SPACE_1)
        loop_caption = QLabel(self.tr("Loop"))
        loop_caption.setObjectName("Caption")
        loop.addWidget(loop_caption)
        loop.addWidget(self.loop_a_button)
        loop.addWidget(self.loop_b_button)
        loop.addWidget(self.loop_clear_button)
        loop.addWidget(self.loop_label)
        row = QHBoxLayout()
        row.setContentsMargins(theme.SPACE_3, 0, theme.SPACE_3, 0)
        row.setSpacing(theme.SPACE_4)
        row.addLayout(playback)
        row.addStretch(1)
        row.addWidget(self.speed_button)
        row.addWidget(self.transpose_stepper)
        row.addLayout(loop)
        row.addStretch(1)
        row.addWidget(self.listening)
        row.addWidget(self.volume)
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
        self.speed_button.speed_requested.connect(self.speed_requested)
        self.transpose_stepper.step_requested.connect(self.transpose_step_requested)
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
        self.timeline.update()

    def set_playing(self, is_playing: bool) -> None:
        self.play_button.set_playing(is_playing)

    def set_speed(self, percent: int) -> None:
        self.speed_button.set_speed(percent)

    def set_transpose(self, semitones: int) -> None:
        self.transpose_stepper.set_value_text(format_transpose(semitones), semitones == 0)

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

    def set_overlay(self, is_overlay: bool) -> None:
        self.setProperty("overlay", is_overlay)
        self.style().unpolish(self)
        self.style().polish(self)
