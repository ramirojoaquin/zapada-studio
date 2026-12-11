"""Docked mixer (REAPER style): one channel strip per lane of the multitrack, with the same colors, order, icons and
translated names, and the master strip on the right.

- **Channel strip** (72 to 84 px): color bar, icon, name with tooltip, pan (L 30 / C / R 30), M, S, the vertical
  fader with its dB scale and its stereo meter, "Play along" and "Open".
- **Master strip**: the general player volume and the output meter.
- **Header**: title, maximize or restore, and close.

The mixer only shows and asks: the multitrack section sets the mix state and the levels, and listens to what the
person changes, as with the lane headers.
"""
from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QContextMenuEvent, QFontMetrics, QPainter, QWheelEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from zapada.app.mixer.click_strip import ClickStrip
from zapada.app.mixer.eq_popover import EqPopover
from zapada.app.mixer.mixer_controls import (
    ChannelFader,
    ChannelMeter,
    EqKnob,
    PanControl,
    format_db,
    frequency_text,
    gain_text,
    pan_text,
)
from zapada.app.mixer.multitrack_lanes import LaneContent
from zapada.app.mixer.recording_bar import RecordingBar
from zapada.app.mixer.recording_controls import ArmButton
from zapada.app.mixer.tracks_panel import make_toggle_letter
from zapada.app.player.listening import VOLUME_CURVE_EXPONENT
from zapada.app.ui import theme
from zapada.app.ui.controls import ElidedLabel, IconButton, set_property
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, bind_call, bind_text, resolve_text, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click, set_tooltip_keeping_reset_hint
from zapada.audio.equalizer import (
    DEFAULT_MID_HZ,
    FLAT_EQ,
    MAX_BAND_DB,
    MAX_HIGH_PASS_HZ,
    MAX_MID_HZ,
    MIN_HIGH_PASS_HZ,
    MIN_MID_HZ,
    EqSettings,
)
from zapada.audio.mix_state import VOLUME_DECIMALS

STRIP_WIDTH = 78
CLICK_COLUMN_WIDTH = 150
RECORDING_COLUMN_WIDTH = 250
MASTER_WIDTH = 92
STRIP_ICON_SIZE = 16
STRIP_BUTTON_SIZE = QSize(30, 22)
# M, S and R of a recorded track share one row of the strip.
ARMABLE_BUTTON_SIZE = QSize(22, 22)
MIXER_MIN_HEIGHT = 230
DEFAULT_MIXER_HEIGHT = 300


class _StripScrollArea(QScrollArea):
    """The vertical mouse wheel also scrolls the strips, which only scroll horizontally."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta()
        if delta.x() == 0 and delta.y() != 0:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - delta.y())
            event.accept()
            return
        super().wheelEvent(event)


class _CenteredLabel(ElidedLabel):
    """The name of the strip: one centered line elided at the end."""

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        elided = QFontMetrics(self.font()).elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter), elided)
        painter.end()


class ChannelStrip(QFrame):
    """The strip of a lane. It emits what the person asks for; `apply` brings it up to date with the mix."""

    mute_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)
    volume_changed = Signal(str, float)
    pan_changed = Signal(str, int)
    eq_changed = Signal(str, str, float)
    eq_reset_requested = Signal(str)
    mine_toggled = Signal(str, bool)
    open_requested = Signal(str)
    arm_requested = Signal(str)
    menu_requested = Signal(str, QPoint)

    def __init__(self, lane: LaneContent, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.lane = lane
        self.track = lane.track
        self._is_muted = False
        self._is_available = True
        self.setObjectName("ChannelStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(STRIP_WIDTH)
        self.color_bar = QFrame()
        self.color_bar.setFixedHeight(3)
        self.color_bar.setStyleSheet(f"background: {lane.color.name()}; border: none;")
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setPixmap(lane.icon.pixmap(QSize(STRIP_ICON_SIZE, STRIP_ICON_SIZE)))
        self.name_label = _CenteredLabel()
        self.name_label.setObjectName("StripName")
        self.pan = PanControl()
        self.pan_label = QLabel()
        self.pan_label.setObjectName("StripPan")
        self.pan_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mute_button = make_toggle_letter(lambda: translate("TracksPanel", "M", "mute"), "MuteButton",
                                              lambda: translate("TracksPanel", "Mute this track"))
        self.solo_button = make_toggle_letter(lambda: translate("TracksPanel", "S", "solo"), "SoloButton",
                                              lambda: translate("TracksPanel", "Solo: hear only the soloed tracks"))
        for button in (self.mute_button, self.solo_button):
            button.setFixedSize(STRIP_BUTTON_SIZE)
        self.arm_button = ArmButton(STRIP_BUTTON_SIZE)
        self.eq_button = QToolButton()
        self.eq_button.setObjectName("StripEq")
        self.eq_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.eq_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.eq_knobs = self._make_eq_knobs()
        self.eq_popover = EqPopover(self.eq_knobs, self)
        self.fader = ChannelFader(digits=VOLUME_DECIMALS)
        self.meter = ChannelMeter()
        self.mine_button = QToolButton()
        self.mine_button.setObjectName("StripMine")
        self.mine_button.setCheckable(True)
        self.mine_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mine_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_button = QToolButton()
        self.open_button.setObjectName("LaneOpen")
        self.open_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_button.setIcon(icon("ph.arrow-square-out"))
        self.open_button.setIconSize(QSize(12, 12))
        self.open_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        bind_text(self.open_button, lambda: translate("Multitrack", "Open"))
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(2)
        buttons.addWidget(self.mute_button)
        buttons.addWidget(self.solo_button)
        buttons.addWidget(self.arm_button)
        level = QHBoxLayout()
        level.setContentsMargins(0, 0, 0, 0)
        level.setSpacing(theme.SPACE_1)
        level.addStretch(1)
        level.addWidget(self.fader)
        level.addWidget(self.meter)
        level.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setSpacing(3)
        layout.addWidget(self.color_bar)
        layout.addWidget(self.icon_label)
        layout.addWidget(self.name_label)
        layout.addWidget(self.pan)
        layout.addWidget(self.pan_label)
        layout.addLayout(buttons)
        layout.addWidget(self.eq_button)
        layout.addLayout(level, 1)
        layout.addWidget(self.mine_button)
        layout.addWidget(self.open_button)
        for widget in (self.pan, self.mine_button, self.open_button):
            layout.setAlignment(widget, Qt.AlignmentFlag.AlignHCenter)
        layout.setContentsMargins(theme.SPACE_1, 0, theme.SPACE_1, theme.SPACE_1)
        self.mute_button.toggled.connect(lambda checked: self.mute_toggled.emit(self.track, checked))
        self.solo_button.toggled.connect(lambda checked: self.solo_toggled.emit(self.track, checked))
        self.fader.value_changed.connect(lambda value: self.volume_changed.emit(self.track, value))
        self.pan.value_changed.connect(self._on_pan_changed)
        self.eq_button.clicked.connect(self._toggle_eq_popover)
        self.eq_popover.flat_requested.connect(lambda: self.eq_reset_requested.emit(self.track))
        for band, knob in self.eq_knobs.items():
            knob.value_changed.connect(lambda value, band=band: self.eq_changed.emit(self.track, band, value))
        self.mine_button.toggled.connect(lambda checked: self.mine_toggled.emit(self.track, checked))
        self.open_button.clicked.connect(lambda: self.open_requested.emit(self.track))
        self.arm_button.arm_requested.connect(lambda: self.arm_requested.emit(self.track))
        self._apply_recorded()
        bind_call(self, self.refresh_texts)
        enable_reset_on_right_click(self.mute_button, lambda: self.mute_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))
        enable_reset_on_right_click(self.solo_button, lambda: self.solo_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))
        enable_reset_on_right_click(self.mine_button, lambda: self.mine_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))
        enable_reset_on_right_click(self.eq_button, lambda: self.eq_reset_requested.emit(self.track),
                                    lambda: translate("Mixer", "flat"))

    def _toggle_eq_popover(self) -> None:
        if self.eq_popover.isVisible():
            self.eq_popover.hide()
        else:
            self.eq_popover.show_beside(self.eq_button)

    @staticmethod
    def _make_eq_knobs() -> dict[str, EqKnob]:
        """The 5 knobs with their range and flat value; the names are set in `refresh_texts`."""
        return {
            "low": EqKnob("low", -MAX_BAND_DB, MAX_BAND_DB, 0.0, gain_text),
            "mid": EqKnob("mid", -MAX_BAND_DB, MAX_BAND_DB, 0.0, gain_text),
            "mid_hz": EqKnob("mid_hz", MIN_MID_HZ, MAX_MID_HZ, DEFAULT_MID_HZ, frequency_text, step=10.0,
                             is_logarithmic=True),
            "high": EqKnob("high", -MAX_BAND_DB, MAX_BAND_DB, 0.0, gain_text),
            "high_pass": EqKnob("high_pass", MIN_HIGH_PASS_HZ, MAX_HIGH_PASS_HZ, 0.0, frequency_text, step=5.0,
                                is_logarithmic=True, has_off=True),
        }

    def set_lane(self, lane: LaneContent) -> None:
        """The new content of the same lane (name, state and color): the strip and its controls are kept."""
        self.lane = lane
        self.color_bar.setStyleSheet(f"background: {lane.color.name()}; border: none;")
        self.icon_label.setPixmap(lane.icon.pixmap(QSize(STRIP_ICON_SIZE, STRIP_ICON_SIZE)))
        self._apply_recorded()
        self.refresh_texts()

    def _apply_recorded(self) -> None:
        """The arm button of a recorded track and, while it is armed, its input level."""
        is_recorded = self.lane.recorded is not None
        self.arm_button.setVisible(is_recorded)
        self.arm_button.set_armed(self.lane.is_armed)
        if not self.lane.is_armed:
            self.arm_button.set_level(0.0)
        for button in (self.mute_button, self.solo_button, self.arm_button):
            button.setFixedSize(ARMABLE_BUTTON_SIZE if is_recorded else STRIP_BUTTON_SIZE)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if self.lane.recorded is None:
            super().contextMenuEvent(event)
            return
        self.menu_requested.emit(self.track, event.globalPos())
        event.accept()

    def refresh_texts(self) -> None:
        title = self.lane.title()
        subtitle = self.lane.subtitle()
        self.name_label.setText(title)
        self.name_label.setToolTip("\n".join(text for text in (title, subtitle) if text))
        self.mine_button.setText(translate("Multitrack", "I play"))
        mine_tooltip = translate("Multitrack", "I play this part")
        set_tooltip_keeping_reset_hint(self.mine_button, mine_tooltip)
        self.open_button.setToolTip(translate("Multitrack", "Open in its viewer (double-click the lane)"))
        self.pan_label.setText(pan_text(self.pan.value()))
        self.eq_button.setText(translate("Mixer", "EQ"))
        set_tooltip_keeping_reset_hint(self.eq_button, translate("Mixer", "Equalizer of this track"))
        labels = {"low": translate("Mixer", "Low"), "mid": translate("Mixer", "Mid"),
                  "mid_hz": translate("Mixer", "Mid Hz"), "high": translate("Mixer", "High"),
                  "high_pass": translate("Mixer", "High-pass")}
        for band, knob in self.eq_knobs.items():
            knob.set_label(lambda text=labels[band]: text)

    def _on_pan_changed(self, percent: int) -> None:
        self.pan_label.setText(pan_text(percent))
        self.pan_changed.emit(self.track, percent)

    def apply(self, is_muted: bool, is_soloed: bool, volume_percent: float, pan_percent: int, is_mine: bool,
              eq: EqSettings = FLAT_EQ) -> None:
        for button, value in ((self.mute_button, is_muted), (self.solo_button, is_soloed),
                              (self.mine_button, is_mine)):
            button.blockSignals(True)
            button.setChecked(value)
            button.blockSignals(False)
        self.fader.set_value(volume_percent)
        self._is_muted = is_muted
        self.fader.setEnabled(self._is_available and not is_muted)
        self.pan.set_value(pan_percent)
        self.pan_label.setText(pan_text(pan_percent))
        for band, value in (("low", eq.low_db), ("mid", eq.mid_db), ("mid_hz", eq.mid_hz), ("high", eq.high_db),
                            ("high_pass", eq.high_pass_hz)):
            self.eq_knobs[band].set_value(value)
        self._show_eq_state(eq != FLAT_EQ)
        self.name_label.setProperty("dimmed", is_muted)
        self.name_label.style().polish(self.name_label)

    def _show_eq_state(self, is_active: bool) -> None:
        """The EQ button with accent while the track is equalized, also with the popup closed."""
        set_property(self.eq_button, "active", is_active)

    def set_available(self, is_available: bool) -> None:
        self._is_available = is_available
        for widget in (self.mute_button, self.solo_button, self.pan, self.mine_button, self.eq_button):
            widget.setEnabled(is_available)
        self.fader.setEnabled(is_available and not self._is_muted)


class ToolColumn(QFrame):
    """A column of the docked mixer for a strip of another kind (Metronome, Recording): a title and the strip as the
    Tracks panel uses it, with vertical scrolling if it has more rows than fit."""

    def __init__(self, width: int, title: Text, content: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ChannelStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(width)
        self.title_label = QLabel()
        self.title_label.setObjectName("StripName")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        bind_text(self.title_label, title)
        self.title_label.setVisible(bool(resolve_text(title)))
        # The controls stack from the top, as in the channel strips; the leftover space stays below.
        holder = QWidget()
        holder_layout = QVBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.setSpacing(0)
        holder_layout.addWidget(content)
        holder_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(holder)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_1, theme.SPACE_2, theme.SPACE_1, theme.SPACE_1)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.title_label)
        layout.addWidget(scroll, 1)


class MasterStrip(QFrame):
    """The master strip: the general player volume and the output meter."""

    volume_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MasterStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(MASTER_WIDTH)
        self.title_label = QLabel()
        self.title_label.setObjectName("StripName")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fader = ChannelFader(exponent=VOLUME_CURVE_EXPONENT, is_master=True)
        self.meter = ChannelMeter(bar_width=7)
        self.db_label = QLabel()
        self.db_label.setObjectName("StripPan")
        self.db_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        level = QHBoxLayout()
        level.setContentsMargins(0, 0, 0, 0)
        level.setSpacing(theme.SPACE_1)
        level.addStretch(1)
        level.addWidget(self.fader)
        level.addWidget(self.meter)
        level.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_1, theme.SPACE_2, theme.SPACE_1, theme.SPACE_1)
        layout.setSpacing(3)
        layout.addWidget(self.title_label)
        layout.addLayout(level, 1)
        layout.addWidget(self.db_label)
        self.fader.value_changed.connect(self._on_fader_changed)
        bind_call(self, self._retranslate)

    def _retranslate(self) -> None:
        self.title_label.setText(translate("Mixer", "Master"))
        self._refresh_db()

    def _refresh_db(self) -> None:
        self.db_label.setText(translate("Mixer",
                                        "{db} dB").format(db=format_db(self.fader.value(), VOLUME_CURVE_EXPONENT)))

    def _on_fader_changed(self, percent: float) -> None:
        self._refresh_db()
        self.volume_changed.emit(int(percent))

    def set_volume(self, percent: int) -> None:
        self.fader.set_value(percent)
        self._refresh_db()


class MixerDock(QFrame):
    """The docked mixer: header, the channel strips with horizontal scrolling and the master strip."""

    mute_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)
    volume_changed = Signal(str, float)
    pan_changed = Signal(str, int)
    eq_changed = Signal(str, str, float)
    eq_reset_requested = Signal(str)
    mine_toggled = Signal(str, bool)
    open_requested = Signal(str)
    arm_requested = Signal(str)
    recorded_menu_requested = Signal(str, QPoint)
    master_volume_changed = Signal(int)
    maximize_toggled = Signal(bool)
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MixerDock")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumHeight(MIXER_MIN_HEIGHT)
        self.strips: dict[str, ChannelStrip] = {}
        self.title_label = QLabel()
        self.title_label.setObjectName("TrackName")
        self.maximize_button = IconButton("ph.arrows-out-simple", "", is_checkable=True)
        self.close_button = IconButton("ph.x", lambda: translate("Mixer", "Close the mixer"))
        bar = QFrame()
        bar.setObjectName("MixerBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_2, theme.SPACE_1)
        bar_layout.setSpacing(theme.SPACE_2)
        bar_layout.addWidget(self.title_label)
        bar_layout.addStretch(1)
        bar_layout.addWidget(self.maximize_button)
        bar_layout.addWidget(self.close_button)
        self.strip_row = QHBoxLayout()
        self.strip_row.setContentsMargins(0, 0, 0, 0)
        self.strip_row.setSpacing(1)
        self.click_strip = ClickStrip()
        # The column title already says "Metronome": repeating it in the strip left no room for M and the volume.
        self.click_strip.title_label.hide()
        self.recording_bar = RecordingBar(shows_tracks=False)
        self.click_column = ToolColumn(CLICK_COLUMN_WIDTH, lambda: translate("Mixer", "Metronome"), self.click_strip)
        self.recording_column = ToolColumn(RECORDING_COLUMN_WIDTH, "", self.recording_bar)
        self.recording_column.hide()
        self.strip_row.addWidget(self.click_column)
        self.strip_row.addWidget(self.recording_column)
        self.strip_row.addStretch(1)
        holder = QWidget()
        holder.setObjectName("MixerStrips")
        holder.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        holder.setLayout(self.strip_row)
        self.scroll_area = _StripScrollArea()
        self.scroll_area.setObjectName("MixerScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setWidget(holder)
        self.scroll_area.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.master = MasterStrip()
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.scroll_area, 1)
        body.addWidget(self.master)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(bar)
        layout.addLayout(body, 1)
        self.maximize_button.toggled.connect(self._on_maximize_toggled)
        self.close_button.clicked.connect(self.close_requested)
        self.master.volume_changed.connect(self.master_volume_changed)
        enable_reset_on_right_click(self.maximize_button, lambda: self.maximize_button.setChecked(False),
                                    lambda: translate("Mixer", "restored"))
        bind_call(self, self._retranslate)

    def _retranslate(self) -> None:
        self.title_label.setText(translate("Mixer", "Mixer"))
        self._refresh_maximize_button()

    def _refresh_maximize_button(self) -> None:
        is_maximized = self.maximize_button.isChecked()
        self.maximize_button.setIcon(icon("ph.arrows-in-simple" if is_maximized else "ph.arrows-out-simple"))
        tooltip = translate("Mixer", "Restore the mixer") if is_maximized else translate("Mixer", "Maximize the mixer")
        set_tooltip_keeping_reset_hint(self.maximize_button, tooltip)

    def _on_maximize_toggled(self, is_maximized: bool) -> None:
        self._refresh_maximize_button()
        self.maximize_toggled.emit(is_maximized)

    def set_maximized(self, is_maximized: bool) -> None:
        """No signal: the caller already arranged the space."""
        self.maximize_button.blockSignals(True)
        self.maximize_button.setChecked(is_maximized)
        self.maximize_button.blockSignals(False)
        self._refresh_maximize_button()

    def is_maximized(self) -> bool:
        return self.maximize_button.isChecked()

    # Datos -----------------------------------------------------------------------------------------------------

    def set_lanes(self, lanes: Sequence[LaneContent]) -> None:
        """With the same lanes the strips are reused; with another set they are rebuilt in the lane order."""
        if [lane.track for lane in lanes] == list(self.strips):
            for lane in lanes:
                self.strips[lane.track].set_lane(lane)
            return
        for strip in self.strips.values():
            self.strip_row.removeWidget(strip)
            strip.hide()
            strip.deleteLater()
        self.strips = {}
        for position, lane in enumerate(lanes):
            strip = self._make_strip(lane)
            self.strips[lane.track] = strip
            self.strip_row.insertWidget(position, strip)
            strip.show()

    def set_recording_available(self, is_available: bool) -> None:
        """Without an audio input there is no recording: the column is hidden (like the strip of the Tracks panel)."""
        self.recording_column.setVisible(is_available)

    def _make_strip(self, lane: LaneContent) -> ChannelStrip:
        strip = ChannelStrip(lane)
        strip.mute_toggled.connect(self.mute_toggled)
        strip.solo_toggled.connect(self.solo_toggled)
        strip.volume_changed.connect(self.volume_changed)
        strip.pan_changed.connect(self.pan_changed)
        strip.eq_changed.connect(self.eq_changed)
        strip.eq_reset_requested.connect(self.eq_reset_requested)
        strip.mine_toggled.connect(self.mine_toggled)
        strip.open_requested.connect(self.open_requested)
        strip.arm_requested.connect(self.arm_requested)
        strip.menu_requested.connect(self.recorded_menu_requested)
        return strip

    def refresh_lanes(self) -> None:
        for strip in self.strips.values():
            strip.refresh_texts()

    def set_lane_mix(self, track: str, is_muted: bool, is_soloed: bool, volume_percent: float, pan_percent: int,
                     is_mine: bool, eq: EqSettings = FLAT_EQ) -> None:
        strip = self.strips.get(track)
        if strip is not None:
            strip.apply(is_muted, is_soloed, volume_percent, pan_percent, is_mine, eq)

    def set_available(self, present: set[str]) -> None:
        for track, strip in self.strips.items():
            strip.set_available(track in present)

    def set_input_level(self, term: str, level: float) -> None:
        """The level of the microphone in the strip of the armed recorded track."""
        strip = self.strips.get(term)
        if strip is not None:
            strip.arm_button.set_level(level)

    def set_levels(self, levels: dict[str, tuple[float, float]]) -> None:
        for track, strip in self.strips.items():
            strip.meter.set_levels(*levels.get(track, (0.0, 0.0)))

    def set_master_levels(self, levels: tuple) -> None:
        self.master.meter.set_levels(*levels)

    def reset_levels(self) -> None:
        """Explicit stop signal from the player: the bars go back to zero without falling gradually."""
        for strip in self.strips.values():
            strip.meter.reset()
        self.master.meter.reset()

    def set_master_volume(self, percent: int) -> None:
        self.master.set_volume(percent)
