"""Herramientas de tocar en el transporte (COMP-01, 02, 04): el metrónomo, la cuenta previa, grabarse y el afinador, a 1
clic desde la pantalla de trabajo. Cada una muestra su estado; cuando no se puede, dice por qué y ofrece el arreglo
(separar los instrumentos, fijar un tempo, volver a 100 %). Solo muestra y pide: quien la usa (WorkView) habla con el
reproductor."""
from __future__ import annotations

import time
from enum import Enum

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_for
from zapada.app.ui import theme
from zapada.app.ui.compact_bar import OverflowMenu
from zapada.app.ui.controls import ChipButton, IconButton, Stepper
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.app.ui.record_chip import RecordChip, record_block_text
from zapada.app.ui.reset_default import enable_reset_on_right_click, reset_hint
from zapada.audio.click import DEFAULT_CLICK_VOLUME_PERCENT, MAX_BPM, MAX_COUNT_IN_BARS, MIN_BPM, ClickSettings

DEFAULT_FIXED_BPM = 120
SECONDS_PER_MINUTE = 60
RECORD_CLOCK_INTERVAL_MS = 500
POPUP_WIDTH = 280


class ClickBlock(Enum):
    """Por qué el clic no puede sonar (NONE: puede)."""

    NONE = "none"
    NEEDS_TRACKS = "needs-tracks"
    NEEDS_TEMPO = "needs-tempo"
    NEEDS_AUDIO = "needs-audio"


def click_block(has_recording: bool, is_mix_loaded: bool, has_click_grid: bool) -> ClickBlock:
    """El motivo por el que el clic no suena, en el orden en que se arregla: sin audio no hay nada que hacer; sin
    pistas separadas se separan; con pistas pero sin pulso se fija un tempo."""
    if not has_recording:
        return ClickBlock.NEEDS_AUDIO
    if not is_mix_loaded:
        return ClickBlock.NEEDS_TRACKS
    if not has_click_grid:
        return ClickBlock.NEEDS_TEMPO
    return ClickBlock.NONE


def click_block_text(block: ClickBlock) -> str:
    """El motivo, en una línea, para el cuadro del metrónomo y la tira Clic del mezclador."""
    if block is ClickBlock.NEEDS_TRACKS:
        return translate("PracticeTools", "The metronome plays over the separated instruments, and this work has "
                                          "none yet.")
    if block is ClickBlock.NEEDS_TEMPO:
        return translate("PracticeTools", "The metronome needs a tempo: set a fixed one or mark the bars of the work.")
    if block is ClickBlock.NEEDS_AUDIO:
        return translate("PracticeTools", "The metronome needs a work with audio.")
    return ""


def shortcut_tip(action_id: str) -> str:
    return tooltip_for(SHORTCUTS_BY_ID[action_id])


def format_record_time(seconds: float) -> str:
    minutes, remainder = divmod(int(max(0.0, seconds)), SECONDS_PER_MINUTE)
    return f"{minutes}:{remainder:02d}"


def make_popup_button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return button


def show_above(popup: QWidget, anchor: QWidget) -> None:
    """El transporte está abajo: la ventanita se abre sobre el control."""
    popup.setFixedHeight(popup.layout().totalHeightForWidth(popup.width()))
    corner = anchor.mapToGlobal(QPoint(0, 0))
    popup.move(corner.x(), corner.y() - popup.height() - theme.SPACE_1)
    popup.show()


class ReasonBox(QWidget):
    """Por qué algo está bloqueado y los botones que lo arreglan; sin motivo queda oculta."""

    separate_requested = Signal()
    fixed_tempo_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.reason_label = QLabel()
        self.reason_label.setObjectName("Caption")
        self.reason_label.setWordWrap(True)
        self.separate_button = make_popup_button("")
        self.tempo_button = make_popup_button("")
        bind_text(self.separate_button, lambda: translate("PracticeTools", "Separate instruments"))
        bind_text(self.tempo_button, lambda: translate("PracticeTools", "Fixed tempo"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.reason_label)
        layout.addWidget(self.separate_button)
        layout.addWidget(self.tempo_button)
        self.separate_button.clicked.connect(self.separate_requested)
        self.tempo_button.clicked.connect(self.fixed_tempo_requested)
        self.set_reason("", False, False)

    def set_reason(self, text: str, has_separate_fix: bool, has_tempo_fix: bool) -> None:
        self.reason_label.setText(text)
        self.reason_label.setVisible(bool(text))
        self.separate_button.setVisible(bool(text) and has_separate_fix)
        self.tempo_button.setVisible(bool(text) and has_tempo_fix)
        self.setVisible(bool(text))


class ClickPopup(QFrame):
    """Ventanita del metrónomo: tempo fijo (Auto por omisión), volumen y, si no puede sonar, el motivo con su arreglo."""

    bpm_requested = Signal(object)
    volume_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.bpm: float | None = None
        self.bpm_stepper = Stepper(lambda: translate("PracticeTools", "Fixed tempo 1 bpm slower"),
                                   lambda: translate("PracticeTools", "Fixed tempo 1 bpm faster"))
        self.bpm_stepper.set_caption(lambda: translate("PracticeTools", "Fixed tempo"))
        for button in (self.bpm_stepper.minus_button, self.bpm_stepper.plus_button):
            button.setAutoRepeat(True)
        self.volume_label = QLabel()
        self.volume_label.setObjectName("Caption")
        bind_text(self.volume_label, lambda: translate("PracticeTools", "Volume"))
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(DEFAULT_CLICK_VOLUME_PERCENT)
        self.volume_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reason_box = ReasonBox()
        bpm_row = QHBoxLayout()
        bpm_row.addWidget(self.bpm_stepper)
        bpm_row.addStretch(1)
        volume_row = QHBoxLayout()
        volume_row.setSpacing(theme.SPACE_2)
        volume_row.addWidget(self.volume_label)
        volume_row.addWidget(self.volume_slider, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_3, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.reason_box)
        layout.addLayout(bpm_row)
        layout.addLayout(volume_row)
        self.setFixedWidth(POPUP_WIDTH)
        self.bpm_stepper.step_requested.connect(self._step_bpm)
        self.volume_slider.valueChanged.connect(self.volume_requested)
        enable_reset_on_right_click(self.bpm_stepper, lambda: self.bpm_requested.emit(None),
                                    lambda: translate("PracticeTools", "Auto"))
        enable_reset_on_right_click(self.volume_slider, lambda: self.volume_slider.setValue(DEFAULT_CLICK_VOLUME_PERCENT),
                                    f"{DEFAULT_CLICK_VOLUME_PERCENT}%")

    def set_bpm(self, bpm: float | None) -> None:
        self.bpm = bpm
        text = translate("PracticeTools", "Auto") if bpm is None else str(round(bpm))
        self.bpm_stepper.set_value_text(text, bpm is None)
        self.bpm_stepper.value_label.setMinimumWidth(40)

    def set_volume(self, percent: int) -> None:
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(percent)
        self.volume_slider.blockSignals(False)

    def _step_bpm(self, direction: int) -> None:
        """De Auto el primer + arranca en el tempo fijo de partida; bajar del mínimo vuelve a Auto."""
        if self.bpm is None:
            if direction > 0:
                self.bpm_requested.emit(float(DEFAULT_FIXED_BPM))
            return
        bpm = round(self.bpm) + direction
        self.bpm_requested.emit(None if bpm < MIN_BPM else float(min(round(MAX_BPM), bpm)))


class ReasonPopup(QFrame):
    """Ventanita con solo un motivo y su arreglo (grabar sin pistas separadas)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.reason_box = ReasonBox()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_3, theme.SPACE_3)
        layout.addWidget(self.reason_box)
        self.setFixedWidth(POPUP_WIDTH)


class PracticeTools(QWidget):
    """Metrónomo (un chip partido con la flecha de sus ajustes), cuenta previa, grabar y afinador. Con poco lugar los
    rótulos pasan a solo ícono de a poco y, en el último nivel, los cuatro pasan a un menú."""

    click_toggled = Signal(bool)
    count_in_requested = Signal(int)
    bpm_requested = Signal(object)
    click_volume_requested = Signal(int)
    record_requested = Signal()
    tuner_requested = Signal()
    separate_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._block = ClickBlock.NONE
        self._can_separate = False
        self._count_in_bars = 0
        self._label_level = 0
        self._is_collapsed = False
        self._is_recording = False
        self._has_mix = False
        self._recording_started = 0.0
        self.metronome_chip = ChipButton("", "painted.metronome", "", True)
        self.metronome_chip.setObjectName("MetronomeChip")
        self.options_button = IconButton("ph.caret-up", lambda: translate("PracticeTools", "Metronome settings"))
        self.options_button.setObjectName("MetronomeOptions")
        self.options_button.setFixedSize(20, theme.ICON_BUTTON_SIZE - 2)
        self.metronome_group = QFrame()
        self.metronome_group.setObjectName("SplitChip")
        self.metronome_group.setFixedHeight(theme.ICON_BUTTON_SIZE - 2)
        group_layout = QHBoxLayout(self.metronome_group)
        group_layout.setContentsMargins(0, 0, 0, 0)
        group_layout.setSpacing(0)
        group_layout.addWidget(self.metronome_chip)
        group_layout.addWidget(self.options_button)
        self.count_in_chip = ChipButton("", "ph.timer", "", True)
        self.count_in_chip.setObjectName("CountInChip")
        self.record_button = RecordChip()
        self.tuner_button = ChipButton("", "painted.tuner")
        self.tuner_button.setObjectName("TunerButton")
        self.menu_button = IconButton("ph.dots-three", lambda: translate("PracticeTools", "Practice tools"))
        self.menu_button.setObjectName("PracticeMenu")
        self.menu_button.hide()
        self.click_popup = ClickPopup(self)
        self.record_popup = ReasonPopup(self)
        self.tools_menu = OverflowMenu(self)
        self._record_timer = QTimer(self)
        self._record_timer.setInterval(RECORD_CLOCK_INTERVAL_MS)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(theme.SPACE_1)
        for control in (self.metronome_group, self.count_in_chip, self.record_button, self.tuner_button):
            self._row.addWidget(control)
            self.tools_menu.register(control, self._row)
        self._row.addWidget(self.menu_button)
        self._connect()
        enable_reset_on_right_click(self.metronome_chip, lambda: self.click_toggled.emit(False),
                                    lambda: translate("PracticeTools", "off"))
        enable_reset_on_right_click(self.count_in_chip, lambda: self.count_in_requested.emit(0),
                                    lambda: translate("PracticeTools", "off"))
        bind_call(self, self._refresh_texts)

    def _connect(self) -> None:
        self.metronome_chip.clicked.connect(self._on_metronome_clicked)
        self.options_button.clicked.connect(self.toggle_click_popup)
        self.count_in_chip.clicked.connect(self._on_count_in_clicked)
        self.record_button.clicked.connect(self._on_record_clicked)
        self.tuner_button.clicked.connect(self.tuner_requested)
        self.menu_button.clicked.connect(self._toggle_tools_menu)
        self._record_timer.timeout.connect(self._refresh_record_time)
        for popup in (self.click_popup, self.record_popup):
            popup.reason_box.separate_requested.connect(self.separate_requested)
            popup.reason_box.separate_requested.connect(popup.hide)
        self.click_popup.reason_box.fixed_tempo_requested.connect(
            lambda: self.bpm_requested.emit(float(DEFAULT_FIXED_BPM)))
        self.click_popup.bpm_requested.connect(self.bpm_requested)
        self.click_popup.volume_requested.connect(self.click_volume_requested)

    def apply_click(self, settings: ClickSettings, block: ClickBlock, can_separate: bool) -> None:
        """Pone el chip, la cuenta y la ventanita al día con el reproductor sin emitir pedidos."""
        self._block = block
        self._can_separate = can_separate
        self._count_in_bars = settings.count_in_bars
        is_on = settings.is_enabled and block is ClickBlock.NONE
        for button, is_checked in ((self.metronome_chip, is_on), (self.count_in_chip, settings.count_in_bars > 0)):
            button.blockSignals(True)
            button.setChecked(is_checked)
            button.blockSignals(False)
        self._set_flag(self.metronome_group, "on", is_on)
        self.click_popup.set_bpm(settings.bpm)
        self.click_popup.set_volume(settings.volume_percent)
        self._refresh_texts()

    @staticmethod
    def _set_flag(widget: QWidget, name: str, is_set: bool) -> None:
        widget.setProperty(name, is_set)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def set_record_state(self, is_recording: bool, has_mix: bool, is_normal_speed: bool) -> None:
        """Grabar necesita las pistas separadas y la obra a 100 % sin transponer."""
        if is_recording and not self._is_recording:
            self._recording_started = time.monotonic()
            self._record_timer.start()
        elif not is_recording:
            self._record_timer.stop()
        self._is_recording, self._has_mix = is_recording, has_mix
        self.record_button.set_block_reason(record_block_text(has_mix, is_normal_speed))
        self.record_button.set_recording(is_recording)
        self._refresh_record_time()
        self._set_flag(self.menu_button, "recording", is_recording)

    def set_record_available(self, is_available: bool) -> None:
        """Sin entrada de audio no hay tomas: el botón no se muestra."""
        self.record_button.setVisible(is_available)

    def set_label_level(self, level: int) -> None:
        """0: todos los rótulos; 1: grabar y afinador quedan con el ícono; 2: también el metrónomo y la cuenta (que
        conserva su número)."""
        self._label_level = level
        self._refresh_texts()

    def set_tight(self, is_tight: bool) -> None:
        """En los niveles más compactos de la barra, los controles van más juntos."""
        self._row.setSpacing(0 if is_tight else theme.SPACE_1)

    def set_collapsed(self, is_collapsed: bool) -> None:
        """En el último nivel de la barra los cuatro pasan a un menú, para que el mínimo de la ventana no suba."""
        self._is_collapsed = is_collapsed
        self.menu_button.setVisible(is_collapsed)
        self.tools_menu.overflow(4 if is_collapsed else 0)
        if not is_collapsed:
            self.tools_menu.hide()
        self._refresh_texts()

    def toggle_click_popup(self) -> None:
        if self.click_popup.isVisible():
            self.click_popup.hide()
        else:
            show_above(self.click_popup, self.metronome_group)

    def _toggle_tools_menu(self) -> None:
        if self.tools_menu.isVisible():
            self.tools_menu.hide()
            return
        self.tools_menu.adjustSize()
        corner = self.menu_button.mapToGlobal(QPoint(self.menu_button.width(), 0))
        self.tools_menu.move(corner.x() - self.tools_menu.sizeHint().width(),
                             corner.y() - self.tools_menu.sizeHint().height() - theme.SPACE_1)
        self.tools_menu.show()

    def _on_metronome_clicked(self) -> None:
        if self._block is not ClickBlock.NONE:
            self.metronome_chip.setChecked(False)
            show_above(self.click_popup, self.metronome_group)
            return
        self.click_toggled.emit(self.metronome_chip.isChecked())

    def _on_count_in_clicked(self) -> None:
        self.count_in_chip.setChecked(self._count_in_bars > 0)
        self.count_in_requested.emit((self._count_in_bars + 1) % (MAX_COUNT_IN_BARS + 1))

    def _on_record_clicked(self) -> None:
        self.record_button.setChecked(self._is_recording)
        if not self._is_recording and not self._has_mix:
            self.record_popup.reason_box.set_reason(
                translate("PracticeTools", "Recording plays your take over the separated instruments, and this work "
                                           "has none yet."), self._can_separate, False)
            show_above(self.record_popup, self.record_button)
            return
        self.record_requested.emit()

    def _refresh_record_time(self) -> None:
        self.record_button.set_elapsed_text(format_record_time(time.monotonic() - self._recording_started))

    def _refresh_texts(self) -> None:
        """Rótulos y tooltips según el estado y el nivel de compactación (también al cambiar de idioma). Dentro del
        menú del último nivel hay lugar para todos los rótulos."""
        level = 0 if self._is_collapsed else self._label_level
        has_metronome_label = level < 2
        self.metronome_chip.setText(translate("PracticeTools", "Metronome") if has_metronome_label else "")
        self.metronome_chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if has_metronome_label
                                               else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.metronome_chip.setToolTip(self._metronome_tooltip())
        bars = self._count_in_bars
        if has_metronome_label:
            self.count_in_chip.setText(self._count_in_label())
        else:
            self.count_in_chip.setText(str(bars) if bars else "")
        self.count_in_chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon
                                              if has_metronome_label or bars else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.count_in_chip.setToolTip(self._count_in_tooltip())
        self.record_button.set_label_visible(level < 1)
        self.tuner_button.setText(translate("PracticeTools", "Tuner") if level < 1 else "")
        self.tuner_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if level < 1
                                             else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.tuner_button.setToolTip(shortcut_tip("show_tuner"))
        block = self._block
        self.click_popup.reason_box.set_reason(
            click_block_text(block), block is ClickBlock.NEEDS_TRACKS and self._can_separate,
            block is ClickBlock.NEEDS_TEMPO)

    def _count_in_label(self) -> str:
        labels = (translate("PracticeTools", "Count-in"), translate("PracticeTools", "Count-in: 1 bar"),
                  translate("PracticeTools", "Count-in: 2 bars"))
        return labels[self._count_in_bars]

    def _metronome_tooltip(self) -> str:
        shortcut = shortcut_tip("toggle_click")
        hint = reset_hint(translate("PracticeTools", "off"))
        if self._block is not ClickBlock.NONE:
            return "\n".join((shortcut, click_block_text(self._block), hint))
        return "\n".join((shortcut, translate("PracticeTools", "Click over the music, following the tempo of the work. "
                                                               "The arrow opens the tempo and the volume."), hint))

    def _count_in_tooltip(self) -> str:
        names = (translate("PracticeTools", "off"), translate("PracticeTools", "1 bar"),
                 translate("PracticeTools", "2 bars"))
        text = translate("PracticeTools", "Count-in before playing from a pause: {state}. Click to change it.").format(
            state=names[self._count_in_bars])
        return "\n".join((shortcut_tip("cycle_count_in"), text, reset_hint(translate("PracticeTools", "off"))))
