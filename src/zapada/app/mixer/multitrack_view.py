"""Multitrack view: the top bar, the header column and the lane canvas.

- **Bar**: "All parts" with the number of tracks, the double click hint, "Lane height" (40 to 140 px, right click
  goes back to 56), the time zoom with the visible seconds and "Follow playhead".
- **Header of each lane** (290 px, 2 lines): color, icon, name, instrument, Open and the lane menu (Split or Join,
  Rename and Restore the original name); below M, S, volume with its meter and the "Play along" switch (exclusive among
  lanes). Below 50 px of height it becomes 1 line without volume. The multitrack is the mixer: M, S and volume come
  from here, over the same mix state. A double click on the name renames the track in place (`track_name_editor`); on
  the rest of the header it opens the lane's part.
- **Strip**: with a part open the view shrinks to a thin row per lane (no bar or controls) and a click on a row
  switches part.

The view only shows and asks: whoever uses it sets the lanes, the mix, the loop and the open part.
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QMouseEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QScrollBar,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.mixer.mixer_controls import ChannelMeter, PanControl
from zapada.app.mixer.multitrack_canvas import (
    CHORDS_ROW_KEY,
    DEFAULT_LANE_HEIGHT,
    FITTED_MIN_LANE_HEIGHT,
    MAX_LANE_HEIGHT,
    MIN_LANE_HEIGHT,
    RULER_BARS_HEIGHT,
    SECTIONS_ROW_KEY,
    STRIP_LANE_HEIGHT,
    ZOOM_BUTTON_FACTOR,
    MultitrackCanvas,
)
from zapada.app.mixer.multitrack_lanes import LaneContent
from zapada.app.mixer.track_name_editor import TrackNameEditor
from zapada.app.mixer.tracks_panel import (
    MUTE_SOLO_SIZE,
    TrackVolume,
    add_rename_actions,
    locked_solo_tooltip,
    make_toggle_letter,
)
from zapada.app.player.transport import shortcut_tip
from zapada.app.ui import theme
from zapada.app.ui.bar_help import HelpButton, explain
from zapada.app.ui.controls import ChipButton, ElidedLabel, IconButton, ToggleSwitch
from zapada.app.ui.expand_caret import ExpandCaret
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, translate
from zapada.app.ui.panel_widgets import make_caption
from zapada.app.ui.reset_default import enable_reset_on_right_click, set_tooltip_keeping_reset_hint
from zapada.app.ui.resize_handle import ThemedSplitter
from zapada.app.ui.zone_bar import Zone, ZoneBar
from zapada.app.viewers.score.key_names import key_display_name
from zapada.audio.playback_clock import PlaybackClock
from zapada.score.harmony import Key
from zapada.structure.document import Section
from zapada.works.annotations import Annotation
from zapada.works.multitrack import ChordSpan
from zapada.works.view_state import DEFAULT_CHORD_SOURCE, DEFAULT_CHORD_STYLE

# Minimum width of the headers (the mockup's); it grows if a name with its instrument does not fit on the first line.
HEADER_WIDTH = 290
# What the person can drag the headers' column to.
HEADER_MIN_WIDTH = 200
HEADER_MAX_WIDTH = 640
COMPACT_LANE_HEIGHT = 50
LANE_ICON_SIZE = 18
STRIP_ICON_SIZE = 12
STRIP_BUTTON_SIZE = QSize(18, 13)
COLOR_BAR_WIDTH = 3
PAN_WIDTH = 44
LANE_HEIGHT_SLIDER_WIDTH = 110
OPEN_BUTTON_HEIGHT = 20
# With little height (the jobs panel open) the strip shrinks down to these lanes and scrolls.
STRIP_MIN_LANES = 1
# How far a child lane's header goes in under its family's.
FAMILY_INDENT = 14


class LaneHeader(QFrame):
    """Header of a lane. It emits what the person asks for; `apply` brings it up to date with the mix."""

    mute_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)
    volume_changed = Signal(str, int)
    pan_changed = Signal(str, int)
    mine_toggled = Signal(str, bool)
    open_requested = Signal(str)
    clicked = Signal(str)
    texts_changed = Signal()
    read_as_requested = Signal(str, QPoint)  # "View as" of a part: its track and the global point under the button
    family_toggled = Signal(str, bool)  # the caret of a family lane: its track and whether it opens
    curation_requested = Signal(str, str)  # Split or Join of a family or section lane: its track and the action
    rename_requested = Signal(str, object)  # the name the person gave the track (a TrackName), or None: its own again

    def __init__(self, lane: LaneContent, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.lane = lane
        self.track = lane.track
        self.is_strip = False
        self._lock_reason = ""
        self.setObjectName("LaneHeader")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.color_bar = QFrame()
        self.color_bar.setFixedWidth(COLOR_BAR_WIDTH)
        self.color_bar.setStyleSheet(f"background: {lane.color.name()}; border: none;")
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_label = ElidedLabel()
        self.name_label.setObjectName("LaneName")
        # The name asks for its whole width before the instrument (the column widens so both fit).
        self.name_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.instrument_label = ElidedLabel()
        self.instrument_label.setObjectName("LaneInstrument")
        self.open_button = QToolButton()
        self.open_button.setObjectName("LaneOpen")
        self.open_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_button.setIcon(icon("ph.arrow-square-out"))
        self.open_button.setIconSize(QSize(14, 14))
        self.open_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.open_button.setFixedHeight(OPEN_BUTTON_HEIGHT)
        bind_text(self.open_button, lambda: translate("Multitrack", "Open"))
        self.options_button = IconButton("ph.dots-three-vertical",
                                         lambda: translate("TracksPanel", "Options of this track"))
        self.options_button.setObjectName("LaneOptions")
        self.options_menu: QMenu | None = None
        self.name_editor: TrackNameEditor | None = None
        self._is_instrument_shown = True
        self.read_as_button = QToolButton()
        self.read_as_button.setObjectName("LaneReadAs")
        self.read_as_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.read_as_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.read_as_button.setIcon(icon("ph.music-notes"))
        self.read_as_button.setIconSize(QSize(14, 14))
        self.read_as_button.setFixedSize(OPEN_BUTTON_HEIGHT, OPEN_BUTTON_HEIGHT)
        self.mute_button = make_toggle_letter(lambda: translate("TracksPanel", "M", "mute"), "MuteButton",
                                              lambda: self._lock_reason or translate("TracksPanel", "Mute this track"))
        self.solo_button = make_toggle_letter(
            lambda: translate("TracksPanel", "S", "solo"), "SoloButton",
            lambda: locked_solo_tooltip() if self._lock_reason else translate(
                "TracksPanel", "Solo: hear only the soloed tracks"))
        self.volume = TrackVolume(lane.color)
        self.volume.lock_text = lambda: self._lock_reason
        self.pan = PanControl()
        self.pan.setFixedWidth(PAN_WIDTH)
        self.meter = ChannelMeter(bar_width=3)
        self.mine_switch = ToggleSwitch()
        self.mine_label = QLabel()
        self.mine_label.setObjectName("LaneMine")
        first_line = self.first_line = QHBoxLayout()
        first_line.setContentsMargins(0, 0, 0, 0)
        first_line.setSpacing(theme.SPACE_1)
        first_line.addWidget(self.name_label)
        first_line.addWidget(self.instrument_label, 1)
        first_line.addWidget(self.read_as_button)
        first_line.addWidget(self.open_button)
        first_line.addWidget(self.options_button)
        second_line = QHBoxLayout()
        second_line.setContentsMargins(0, 0, 0, 0)
        second_line.setSpacing(theme.SPACE_1)
        second_line.addWidget(self.mute_button)
        second_line.addWidget(self.solo_button)
        second_line.addWidget(self.volume)
        second_line.addWidget(self.pan)
        second_line.addStretch(1)
        second_line.addWidget(self.mine_switch)
        second_line.addWidget(self.mine_label)
        self.lines = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.lines.setContentsMargins(0, 0, 0, 0)
        self.lines.setSpacing(4)
        self.lines.addLayout(first_line)
        self.lines.addLayout(second_line)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, theme.SPACE_2, 0)
        layout.setSpacing(theme.SPACE_2)
        # A group lane carries its caret; its children go indented under it, like the mixer's rows.
        self.caret: ExpandCaret | None = None
        if lane.is_group:
            self.caret = ExpandCaret(lambda: translate("Multitrack", "Show or hide its parts"), True)
            self.caret.toggled.connect(lambda is_open: self.family_toggled.emit(self.track, is_open))
        if lane.families:
            layout.addSpacing(FAMILY_INDENT * len(lane.families))
        layout.addWidget(self.color_bar)
        if self.caret is not None:
            layout.addWidget(self.caret)
        layout.addWidget(self.icon_label)
        layout.addLayout(self.lines, 1)
        layout.setAlignment(self.lines, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.meter)
        self.mute_button.toggled.connect(lambda checked: self.mute_toggled.emit(self.track, checked))
        self.solo_button.toggled.connect(lambda checked: self.solo_toggled.emit(self.track, checked))
        self.volume.volume_changed.connect(lambda value: self.volume_changed.emit(self.track, value))
        self.pan.value_changed.connect(lambda value: self.pan_changed.emit(self.track, value))
        self.mine_switch.toggled.connect(lambda checked: self.mine_toggled.emit(self.track, checked))
        self.open_button.clicked.connect(lambda: self.open_requested.emit(self.track))
        self.options_button.clicked.connect(self._show_options)
        self.read_as_button.clicked.connect(
            lambda: self.read_as_requested.emit(self.track, self.read_as_button.mapToGlobal(
                QPoint(0, self.read_as_button.height()))))
        self.set_layout_mode(DEFAULT_LANE_HEIGHT, False)
        # First the texts and then the right click reset, which adds its line at the end of the tooltip.
        bind_call(self, self.refresh_texts)
        enable_reset_on_right_click(self.mute_button, lambda: self.mute_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))
        enable_reset_on_right_click(self.solo_button, lambda: self.solo_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))
        enable_reset_on_right_click(self.mine_switch, lambda: self.mine_switch.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))

    def _show_options(self) -> None:
        """The lane menu: Split or Join (the Tracks panel's commands for this track), Rename and, for a renamed track,
        its own name back."""
        menu = QMenu(self)
        menu.setObjectName("LaneOptionsMenu")
        for command in self.lane.curation_commands():
            menu.addAction(command.menu_text, lambda command=command: self.curation_requested.emit(
                command.key, command.action))
        if not menu.isEmpty():
            menu.addSeparator()
        if self.lane.node is not None:
            add_rename_actions(menu, self.lane.node, self.start_rename,
                               lambda: self.rename_requested.emit(self.track, None))
        if self.options_menu is not None:
            self.options_menu.deleteLater()
        self.options_menu = menu
        menu.popup(self.options_button.mapToGlobal(QPoint(0, self.options_button.height())))

    def _refresh_options_button(self) -> None:
        self.options_button.setVisible(not self.is_strip
                                       and (self.lane.node is not None or bool(self.lane.curation_commands())))

    def start_rename(self) -> None:
        """Opens the inline editor in place of the name (and the instrument beside it), with the name selected."""
        if self.name_editor is not None or self.is_strip or self.lane.node is None:
            return
        editor = TrackNameEditor(self.lane.title(), self)
        editor.name_chosen.connect(lambda name: self._end_rename(True, name))
        editor.cancelled.connect(lambda: self._end_rename(False, None))
        self.first_line.insertWidget(self.first_line.indexOf(self.name_label), editor, 1)
        self._is_instrument_shown = not self.instrument_label.isHidden()
        self.name_label.hide()
        self.instrument_label.hide()
        self.name_editor = editor
        editor.start()

    def _end_rename(self, is_renamed: bool, name) -> None:
        editor = self.name_editor
        if editor is None:
            return
        self.name_editor = None
        editor.hide()
        editor.deleteLater()
        self.name_label.show()
        self.instrument_label.setVisible(self._is_instrument_shown)
        if is_renamed:
            self.rename_requested.emit(self.track, name)

    def set_locked(self, reason: str) -> None:
        """A percussion instrument whose sound is inside its group's recording cannot be muted, leveled or panned alone:
        `reason` says why in their tooltips. Its S stays on, it plays the instrument as MIDI. Empty `reason` leaves the
        controls as the caller enabled them."""
        self._lock_reason = reason
        if reason:
            for widget in (self.mute_button, self.volume, self.pan):
                widget.setEnabled(False)
        self.pan.set_lock_reason(reason)
        set_tooltip_keeping_reset_hint(self.mute_button, reason or translate("TracksPanel", "Mute this track"))
        set_tooltip_keeping_reset_hint(
            self.solo_button, locked_solo_tooltip() if reason else translate(
                "TracksPanel", "Solo: hear only the soloed tracks"))
        self.volume.refresh_tooltip()

    def set_lane(self, lane: LaneContent) -> None:
        """The new content of the same lane (name, notes, state, color): the header and its controls are kept."""
        self.lane = lane
        self.color_bar.setStyleSheet(f"background: {lane.color.name()}; border: none;")
        self.volume.meter.color = lane.color
        size = STRIP_ICON_SIZE if self.is_strip else LANE_ICON_SIZE
        self.icon_label.setPixmap(lane.icon.pixmap(QSize(size, size)))
        self._refresh_options_button()
        self.refresh_texts()

    def refresh_texts(self) -> None:
        title = self.lane.title()
        subtitle = self.lane.subtitle()
        self.name_label.setText(title)
        self.instrument_label.setText(subtitle)
        self.name_label.setToolTip("\n".join(text for text in (title, subtitle) if text))
        self.mine_label.setText(translate("Multitrack", "I play"))
        mine_tooltip = (translate("Multitrack", "I play this part") if self.lane.has_drawing()
                        else translate("Multitrack", "I play this part (its notes are not here yet)"))
        set_tooltip_keeping_reset_hint(self.mine_switch, mine_tooltip)
        self.mine_label.setToolTip(mine_tooltip)
        self.open_button.setToolTip(translate("Multitrack", "Open in its viewer (double-click the lane)"))
        self.read_as_button.setToolTip(
            translate("Multitrack", "View this part as any instrument (flute, violin, ...)"))
        self.texts_changed.emit()

    @staticmethod
    def _asked_width(widget: QWidget) -> int:
        return max(min(widget.sizeHint().width(), widget.maximumWidth()), widget.minimumWidth())

    def full_width(self, is_minimum: bool = False) -> int:
        """The width the header asks for so the name and the instrument show whole in its current layout: the 2 lines
        side by side in one (compact lane or strip) or one over the other (the widest of both). With `is_minimum`, the
        narrowest it can be without its controls overlapping: both texts at their elided minimum."""
        self.ensurePolished()
        spacing = theme.SPACE_1

        def text_width(label: QLabel) -> int:
            return label.minimumWidth() if is_minimum else label.sizeHint().width()

        first = [text_width(self.name_label)]
        if not self.instrument_label.isHidden():
            first.append(text_width(self.instrument_label))
        first += [self._asked_width(widget) for widget in (self.read_as_button, self.open_button, self.options_button)
                  if not widget.isHidden()]
        second = [self._asked_width(widget) for widget in (self.mute_button, self.solo_button)]
        second += [self.volume.minimumSizeHint().width() if not self.volume.isHidden() else 0]
        second += [self.pan.width() if not self.pan.isHidden() else 0]
        second += [widget.sizeHint().width() for widget in (self.mine_switch, self.mine_label)
                   if not widget.isHidden()]
        second = [width for width in second if width]
        if self.lines.direction() == QBoxLayout.Direction.LeftToRight:
            line = (sum(first) + sum(second) + (len(first) - 1 + len(second) - 1) * spacing
                    + self.lines.spacing())
        else:
            line = max(sum(first) + (len(first) - 1) * spacing, sum(second) + (len(second) - 1) * spacing)
        tree_width = FAMILY_INDENT * len(self.lane.families) + (
            self.caret.width() + theme.SPACE_2 if self.caret is not None else 0)
        meter_width = 0 if self.meter.isHidden() else self.meter.minimumWidth()
        return (tree_width + COLOR_BAR_WIDTH + self.icon_label.width() + 4 * theme.SPACE_2 + meter_width + line)

    def set_layout_mode(self, height: int, is_strip: bool) -> None:
        """2 lines; 1 without volume below COMPACT_LANE_HEIGHT; in the strip only color, icon and name."""
        self.is_strip = is_strip
        is_compact = height < COMPACT_LANE_HEIGHT
        size = STRIP_ICON_SIZE if is_strip else LANE_ICON_SIZE
        self.icon_label.setPixmap(self.lane.icon.pixmap(QSize(size, size)))
        self.icon_label.setFixedSize(size + 4, size + 4)
        self.lines.setDirection(QBoxLayout.Direction.LeftToRight if is_compact or is_strip
                                else QBoxLayout.Direction.TopToBottom)
        self.instrument_label.setVisible(not is_strip and not is_compact)
        self.open_button.setVisible(not is_strip and not self.lane.is_family)
        self.read_as_button.setVisible(not is_strip and not self.lane.is_family)
        self._refresh_options_button()
        if self.caret is not None:
            self.caret.setVisible(not is_strip)
        for widget in (self.mine_switch, self.mine_label):
            widget.setVisible(not is_strip)
        # The strip keeps M, S and a small volume: they are the same controls and the same mix as the lane's.
        button_size = STRIP_BUTTON_SIZE if is_strip else MUTE_SOLO_SIZE
        for button in (self.mute_button, self.solo_button):
            button.setFixedSize(button_size)
        self.volume.set_compact(is_strip)
        self.volume.setVisible(is_strip or not is_compact)
        self.pan.setVisible(not is_strip and not is_compact)
        self.meter.setVisible(not is_strip)
        self._set_flag("strip", is_strip)
        self.texts_changed.emit()

    def apply(self, is_muted: bool, is_soloed: bool, volume_percent: int, is_mine: bool, pan_percent: int = 0) -> None:
        for button, value in ((self.mute_button, is_muted), (self.solo_button, is_soloed),
                              (self.mine_switch, is_mine)):
            button.blockSignals(True)
            button.setChecked(value)
            button.blockSignals(False)
        self.mine_switch.update()
        self.volume.set_volume(volume_percent)
        self.volume.slider.setEnabled(not is_muted)
        self.pan.set_value(pan_percent)
        self.name_label.setProperty("dimmed", is_muted)
        self.name_label.style().polish(self.name_label)
        self._set_flag("mine", is_mine)

    def set_highlight(self, is_selected: bool, is_open: bool) -> None:
        self._set_flag("selected", is_selected)
        self._set_flag("open", is_open)

    def _set_flag(self, name: str, value: bool) -> None:
        if self.property(name) != value:
            self.setProperty(name, value)
            self.style().polish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.track)
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """A double click on the name renames the track; anywhere else on the header it opens its part."""
        if event.button() == Qt.MouseButton.LeftButton and not self.is_strip:
            if self.childAt(event.position().toPoint()) is self.name_label and self.lane.node is not None:
                self.start_rename()
                return
            if not self.lane.is_family:
                self.open_requested.emit(self.track)
                return
        super().mouseDoubleClickEvent(event)


class _HeaderColumn(QWidget):
    """Where the headers go, each at the height of its lane (they move with the canvas scrolling)."""

    def __init__(self, view: MultitrackView) -> None:
        super().__init__()
        self._view = view
        self.setObjectName("MultitrackHeaders")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._view.place_headers()


class _LanesArea(QWidget):
    """The canvas and its scroll bar; it says when its size changed, which is what the fitted lane height depends on."""

    resized = Signal()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.resized.emit()


DEFAULT_CHORD_OPTIONS = (DEFAULT_CHORD_SOURCE, DEFAULT_CHORD_STYLE, False)


class WholeTextLabel(QLabel):
    """A hint that takes the free width of a bar: it shows its whole text or nothing, never a clipped or elided one (its
    text stays reachable as the tooltip of the bar's title)."""

    def __init__(self) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def paintEvent(self, event) -> None:
        if self.fontMetrics().horizontalAdvance(self.text()) <= self.width():
            super().paintEvent(event)


class MultitrackBar(ZoneBar):
    """Top bar of the multitrack, with the zones and the layouts of the viewer bars (Automatic picks one for the size
    of the multitrack): what the lanes are, what is shown (Follow playhead, Mixer), how it looks (the lane height and
    the zoom) and the window. When it does not fit, the captions of the lane height and the track count go first, so
    the bar never widens the window. The lanes keep the height they had."""

    secondary_labels: tuple[QWidget, ...] = ()

    def apply_text_level(self, level: int) -> None:
        for label in self.secondary_labels:
            label.setVisible(level < 2)


class MultitrackView(QWidget):
    """Bar, headers and canvas of the multitrack. It emits what the person asks for."""

    mute_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)
    volume_changed = Signal(str, int)
    pan_changed = Signal(str, int)
    mine_toggled = Signal(str, bool)
    open_requested = Signal(str)
    mixer_toggled = Signal(bool)
    transcribe_requested = Signal(str)
    seek_requested = Signal(float)
    loop_requested = Signal(float, float)
    section_rename_requested = Signal(int)
    section_boundary_moved = Signal(int, float)
    annotation_requested = Signal(str)
    annotation_add_requested = Signal(float)
    harmony_requested = Signal(str)  # CHORDS_ROW_KEY or SECTIONS_ROW_KEY: read or search (again)
    chord_options_requested = Signal(str, str, bool)  # source, style and whether it simplifies
    chord_level_requested = Signal(bool)  # expanded (True) or general chords
    chord_sheet_requested = Signal()
    read_as_requested = Signal(str, QPoint)
    curation_requested = Signal(str, str)
    rename_requested = Signal(str, object)
    header_width_changed = Signal(int)  # the width the person gave the headers' column (0: the one that fits)

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MultitrackView")
        self.canvas = MultitrackCanvas(clock)
        self.headers: dict[str, LaneHeader] = {}
        # Every lane in the tree's order and the families the person closed (the canvas only gets the open ones).
        self.all_lanes: list[LaneContent] = []
        self.closed_families: set[str] = set()
        self._is_height_fitted = True
        self._key: Key | None = None
        self.top_bar = self._build_top_bar()
        self.corner = QFrame()
        self.corner.setObjectName("MultitrackCorner")
        self.corner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.corner_bars = self._corner_row(lambda: translate("Multitrack", "Bars"),
                                            lambda: translate("Multitrack", "A-B loop: drag"), "CornerLabel")
        self.corner_chords = self._corner_row(lambda: translate("Multitrack", "Chords"), self._key_name,
                                              "CornerTitle")
        self.corner_sections = self._corner_row(lambda: translate("Multitrack", "Sections"),
                                                lambda: translate("Multitrack", "Click: loop"), "CornerLabel")
        self._build_chords_menu()
        self._build_sections_menu()
        corner_layout = QVBoxLayout(self.corner)
        corner_layout.setContentsMargins(theme.SPACE_2, 0, theme.SPACE_2, 0)
        corner_layout.setSpacing(0)
        corner_layout.addWidget(self.corner_bars)
        corner_layout.addWidget(self.corner_chords)
        corner_layout.addWidget(self.corner_sections)
        self.header_column = _HeaderColumn(self)
        column = QWidget()
        column.setMinimumWidth(HEADER_MIN_WIDTH)
        column.setMaximumWidth(HEADER_MAX_WIDTH)
        self.header_column_holder = column
        column_layout = QVBoxLayout(column)
        column_layout.setContentsMargins(0, 0, 0, 0)
        column_layout.setSpacing(0)
        column_layout.addWidget(self.corner)
        column_layout.addWidget(self.header_column, 1)
        self.scroll_bar = QScrollBar(Qt.Orientation.Vertical)
        self.scroll_bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lanes_area = _LanesArea()
        lanes_area.resized.connect(self._refit_lanes)
        lanes_layout = QHBoxLayout(lanes_area)
        lanes_layout.setContentsMargins(0, 0, 0, 0)
        lanes_layout.setSpacing(0)
        lanes_layout.addWidget(self.canvas, 1)
        lanes_layout.addWidget(self.scroll_bar)
        # The handle between the headers and the lanes sets the width of the headers' column; the lanes take the rest.
        self.header_splitter = ThemedSplitter(Qt.Orientation.Horizontal)
        self.header_splitter.addWidget(column)
        self.header_splitter.addWidget(lanes_area)
        self.header_splitter.setStretchFactor(0, 0)
        self.header_splitter.setStretchFactor(1, 1)
        self.header_splitter.splitterMoved.connect(self._on_header_splitter_moved)
        self.header_splitter.handle_reset_requested.connect(lambda _index: self.set_header_width(0, True))
        self._chosen_header_width = 0
        self._header_width = HEADER_WIDTH
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.top_bar)
        layout.addWidget(self.header_splitter, 1)
        self.canvas.view_changed.connect(self._on_view_changed)
        self.canvas.seek_requested.connect(self.seek_requested)
        self.canvas.loop_requested.connect(self.loop_requested)
        self.canvas.section_rename_requested.connect(self.section_rename_requested)
        self.canvas.section_boundary_moved.connect(self.section_boundary_moved)
        self.canvas.annotation_requested.connect(self.annotation_requested)
        self.canvas.annotation_add_requested.connect(self.annotation_add_requested)
        self.canvas.harmony_requested.connect(self.harmony_requested)
        self.canvas.open_requested.connect(self._open_lane)
        self.canvas.transcribe_requested.connect(self.transcribe_requested)
        self.canvas.selection_changed.connect(self._refresh_highlights)
        self.scroll_bar.valueChanged.connect(lambda value: self.canvas.set_scroll(float(value)))
        self._refresh_corner()
        bind_call(self, self._retranslate)

    # Construction ----------------------------------------------------------------------------------------------

    def _build_top_bar(self) -> QWidget:
        bar = MultitrackBar()
        bar.setObjectName("MultitrackBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.title_label = QLabel()
        self.title_label.setObjectName("TrackName")
        self.count_label = make_caption("")
        self.hint_label = WholeTextLabel()
        self.hint_label.setObjectName("Muted")

        def hint() -> str:
            return translate("Multitrack", 'Double-click a lane or "Open" to see it in its viewer')

        bind_text(self.hint_label, hint)
        bind_tooltip(self.title_label, hint)
        self.height_caption = make_caption(lambda: translate("Multitrack", "Lane height"))
        self.height_slider = QSlider(Qt.Orientation.Horizontal)
        self.height_slider.setRange(MIN_LANE_HEIGHT, MAX_LANE_HEIGHT)
        self.height_slider.setValue(DEFAULT_LANE_HEIGHT)
        self.height_slider.setFixedWidth(LANE_HEIGHT_SLIDER_WIDTH)
        self.height_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bind_tooltip(self.height_slider, lambda: translate("Multitrack", "Height of the lanes"))
        self.height_label = make_caption("")
        for caption in (self.count_label, self.height_caption, self.height_label):
            caption.setWordWrap(False)
        self.zoom_out_button = IconButton("ph.magnifying-glass-minus",
                                          lambda: translate("Multitrack", "Zoom out (Ctrl+wheel)"))
        self.zoom_label = make_caption("")
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setMinimumWidth(44)
        self.zoom_in_button = IconButton("ph.magnifying-glass-plus",
                                         lambda: translate("Multitrack", "Zoom in (Ctrl+wheel)"))
        self.follow_chip = ChipButton(lambda: translate("Multitrack", "Follow playhead"), is_checkable=True,
                                      tooltip=lambda: translate("Multitrack",
                                                                "The lanes follow the playhead while it plays"))
        self.follow_chip.setChecked(True)
        self.mixer_chip = ChipButton(lambda: translate("Multitrack", "Mixer"), "ph.faders",
                                    lambda: shortcut_tip("toggle_mixer"), is_checkable=True)
        self.help_button = HelpButton(bar)
        explain(self.follow_chip, lambda: translate("Multitrack", "Follow playhead"),
                lambda: translate("Multitrack", "The lanes follow the playhead while it plays. Turn it off to look "
                                                "at another part of the work while it plays."))
        explain(self.mixer_chip, lambda: translate("Multitrack", "Mixer"),
                lambda: translate("Multitrack", "Opens the mixer below the lanes, with a strip per track."),
                "toggle_mixer")
        explain(self.height_slider, lambda: translate("Multitrack", "Lane height"),
                lambda: translate("Multitrack", "Makes every lane taller or lower."))
        for button in (self.zoom_out_button, self.zoom_in_button):
            explain(button, lambda: translate("Multitrack", "Zoom"),
                    lambda: translate("Multitrack", "Shows more or less time in the lanes (also Ctrl and the "
                                                    "wheel). Right click shows the whole work."))
        # The zones of the viewer bars, in their order: the part (what the lanes are), what is shown, how it is seen
        # and the window.
        for zone, widgets in ((Zone.PART, (self.title_label, self.count_label, self.hint_label)),
                              (Zone.SHOW, (self.follow_chip, self.mixer_chip)),
                              (Zone.VIEW, (self.height_caption, self.height_slider, self.height_label,
                                           self.zoom_out_button, self.zoom_label, self.zoom_in_button)),
                              (Zone.WINDOW, (bar.layout_button, self.help_button))):
            for widget in widgets:
                bar.add_control(zone, widget)
        layout = QVBoxLayout(bar)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_2, theme.SPACE_1)
        layout.setSpacing(0)
        layout.addLayout(bar.rows)
        bar.finish_zones()
        self.height_slider.valueChanged.connect(self._on_height_slider)
        self.zoom_in_button.clicked.connect(lambda: self.canvas.zoom(ZOOM_BUTTON_FACTOR))
        self.zoom_out_button.clicked.connect(lambda: self.canvas.zoom(1 / ZOOM_BUTTON_FACTOR))
        self.follow_chip.toggled.connect(self._on_follow_toggled)
        self.mixer_chip.toggled.connect(self.mixer_toggled)
        enable_reset_on_right_click(self.height_slider, lambda: self.set_lane_height(DEFAULT_LANE_HEIGHT),
                                    f"{DEFAULT_LANE_HEIGHT} px")
        enable_reset_on_right_click(self.zoom_in_button, self.show_whole_work,
                                    lambda: translate("Multitrack", "the whole work"))
        enable_reset_on_right_click(self.zoom_out_button, self.show_whole_work,
                                    lambda: translate("Multitrack", "the whole work"))
        enable_reset_on_right_click(self.mixer_chip, lambda: self.mixer_chip.setChecked(False),
                                    lambda: translate("Multitrack", "closed"))
        enable_reset_on_right_click(self.follow_chip, lambda: self.follow_chip.setChecked(True),
                                    lambda: translate("Multitrack", "on"))
        bar.secondary_labels = (self.height_caption, self.height_label, self.count_label)
        return bar

    def _key_name(self) -> str:
        """The key of the Chords lane in the current language; empty without a key."""
        return key_display_name(self._key) if self._key is not None else ""

    def _corner_row(self, title, detail, title_name: str) -> QWidget:
        row = QWidget()
        title_label = make_caption(title, title_name)
        row.title_label = title_label
        detail_label = make_caption(detail, "CornerLabel")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(title_label)
        layout.addStretch(1)
        layout.addWidget(detail_label)
        row.detail_label = detail_label
        return row

    def _swap_corner_title_for_menu_button(self, row: QWidget, title, tooltip) -> QToolButton:
        """The label of a corner row becomes a button that opens its options menu."""
        button = QToolButton()
        button.setObjectName("CornerMenuButton")
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        bind_text(button, lambda: f"{title()} ▾")
        bind_tooltip(button, tooltip)
        layout = row.layout()
        layout.replaceWidget(row.title_label, button)
        row.title_label.hide()
        row.menu_button = button
        return button

    def _build_chords_menu(self) -> None:
        """The menu of the Chords label: where they come from, how they are written, simplify, read again and the sheet.
        """
        button = self._swap_corner_title_for_menu_button(
            self.corner_chords, lambda: translate("Multitrack", "Chords"),
            lambda: translate("Multitrack", "Chord options: source, names or degrees, simplify"))
        menu = QMenu(button)
        self.chords_menu = menu
        self.chord_source_actions: dict[str, QAction] = {}
        self.chord_style_actions: dict[str, QAction] = {}
        source_group, style_group = QActionGroup(menu), QActionGroup(menu)
        bind_text(menu.addSection(""), lambda: translate("Multitrack", "Source"))
        for value, label in (("audio", lambda: translate("Multitrack", "Audio")),
                             ("notes", lambda: translate("Multitrack", "Notes"))):
            self.chord_source_actions[value] = self._add_chord_choice(menu, source_group, label)
        bind_text(menu.addSection(""), lambda: translate("Multitrack", "Written as"))
        for value, label in (("names", lambda: translate("Multitrack", "Names")),
                             ("degrees", lambda: translate("Multitrack", "Degrees")),
                             ("both", lambda: translate("Multitrack", "Both"))):
            self.chord_style_actions[value] = self._add_chord_choice(menu, style_group, label)
        menu.addSeparator()
        self.chord_simplify_action = menu.addAction("")
        self.chord_simplify_action.setCheckable(True)
        bind_text(self.chord_simplify_action, lambda: translate("Multitrack", "Simplify"))
        self.chord_expanded_action = menu.addAction("")
        self.chord_expanded_action.setCheckable(True)
        bind_text(self.chord_expanded_action, lambda: translate("Multitrack", "Expanded"))
        self.chord_expanded_action.triggered.connect(
            lambda: self.chord_level_requested.emit(self.chord_expanded_action.isChecked()))
        self.read_chords_action = menu.addAction("")
        bind_text(self.read_chords_action, lambda: translate("Multitrack", "Read again"))
        self.read_chords_action.triggered.connect(lambda: self.harmony_requested.emit(CHORDS_ROW_KEY))
        self.chord_sheet_action = menu.addAction("")
        bind_text(self.chord_sheet_action, lambda: translate("Multitrack", "Chord sheet"))
        self.chord_sheet_action.triggered.connect(self.chord_sheet_requested)
        for action in (*self.chord_source_actions.values(), *self.chord_style_actions.values(),
                       self.chord_simplify_action):
            action.triggered.connect(self._emit_chord_options)
        button.setMenu(menu)
        enable_reset_on_right_click(button, self._reset_chord_options,
                                    lambda: translate("Multitrack", "audio, names, not simplified, general chords"))

    @staticmethod
    def _add_chord_choice(menu: QMenu, group: QActionGroup, label) -> QAction:
        action = menu.addAction("")
        action.setCheckable(True)
        group.addAction(action)
        bind_text(action, label)
        return action

    def chord_options(self) -> tuple[str, str, bool]:
        """What is checked in the chords menu: source, style and whether it simplifies."""
        source = next(value for value, action in self.chord_source_actions.items() if action.isChecked())
        style = next(value for value, action in self.chord_style_actions.items() if action.isChecked())
        return source, style, self.chord_simplify_action.isChecked()

    def show_chord_options(self, source: str, style: str, is_simplified: bool, has_audio_chords: bool) -> None:
        """Checks in the menu what was saved, without notifying; the Audio source is only offered with chords read from
        the audio."""
        self.chord_source_actions[source].setChecked(True)
        self.chord_source_actions["audio"].setEnabled(has_audio_chords)
        self.chord_style_actions[style].setChecked(True)
        self.chord_simplify_action.setChecked(is_simplified)

    def show_chord_level(self, is_expanded: bool, has_expanded: bool) -> None:
        """Checks the saved level without notifying; it is only offered when the audio chords have an expanded
        level."""
        self.chord_expanded_action.setChecked(is_expanded)
        self.chord_expanded_action.setEnabled(has_expanded)

    def _reset_chord_options(self) -> None:
        self._choose_chord_options(*DEFAULT_CHORD_OPTIONS)
        self.chord_expanded_action.setChecked(False)
        self.chord_level_requested.emit(False)

    def _choose_chord_options(self, source: str, style: str, is_simplified: bool) -> None:
        self.show_chord_options(source, style, is_simplified, self.chord_source_actions["audio"].isEnabled())
        self._emit_chord_options()

    def _emit_chord_options(self, *_ignored) -> None:
        self.chord_options_requested.emit(*self.chord_options())

    def _build_sections_menu(self) -> None:
        button = self._swap_corner_title_for_menu_button(
            self.corner_sections, lambda: translate("Multitrack", "Sections"), lambda: translate(
                "Multitrack", "Click: loop · double click: rename · drag an edge to move it"))
        menu = QMenu(button)
        self.find_sections_action = menu.addAction("")
        bind_text(self.find_sections_action, lambda: translate("Multitrack", "Find again"))
        self.find_sections_action.triggered.connect(lambda: self.harmony_requested.emit(SECTIONS_ROW_KEY))
        button.setMenu(menu)
        self.corner_sections.detail_label.hide()

    def set_harmony_progress(self, status: dict[str, str]) -> None:
        """What the empty chord and section rows say while their job runs (row key and text); a row not in `status`
        shows its button again."""
        if status != self.canvas.harmony_status:
            self.canvas.harmony_status = dict(status)
            self.canvas.update()

    def _retranslate(self) -> None:
        self.title_label.setText(translate("Multitrack", "All parts"))
        self.count_label.setText(translate("Multitrack", "%n tracks", None, len(self.canvas.lanes)))
        self._refresh_labels()

    # Datos -----------------------------------------------------------------------------------------------------

    def set_lanes(self, lanes: Sequence[LaneContent]) -> None:
        """With the same lanes (each `refresh_work`) the headers are reused and the chosen height is kept; with another
        set they are rebuilt and, if the height was still shared automatically, it is shared again."""
        self.all_lanes = list(lanes)
        self.closed_families &= {lane.track for lane in lanes if lane.is_group}
        self.canvas.lanes = self._open_lanes()
        self._refresh_corner()
        if [lane.track for lane in lanes] == list(self.headers):
            for lane in lanes:
                self.headers[lane.track].set_lane(lane)
        else:
            for header in self.headers.values():
                header.hide()
                header.deleteLater()
            self.headers = {}
            for lane in lanes:
                self.headers[lane.track] = self._make_header(lane)
        self._retranslate()
        self._fit_header_width()
        self._relayout()

    def _make_header(self, lane: LaneContent) -> LaneHeader:
        header = LaneHeader(lane, self.header_column)
        header.mute_toggled.connect(self.mute_toggled)
        header.solo_toggled.connect(self.solo_toggled)
        header.volume_changed.connect(self.volume_changed)
        header.pan_changed.connect(self.pan_changed)
        header.mine_toggled.connect(self.mine_toggled)
        header.open_requested.connect(self.open_requested)
        header.read_as_requested.connect(self.read_as_requested)
        header.family_toggled.connect(self.set_family_open)
        header.curation_requested.connect(self.curation_requested)
        header.rename_requested.connect(self.rename_requested)
        header.clicked.connect(self._on_header_clicked)
        header.texts_changed.connect(self._fit_header_width)
        header.show()
        return header

    def _open_lanes(self) -> list[LaneContent]:
        return [lane for lane in self.all_lanes if not self.closed_families.intersection(lane.families)]

    def set_family_open(self, track: str, is_open: bool) -> None:
        """Opens or closes a group lane: closed, its children's lanes leave the canvas and their headers hide."""
        if is_open:
            self.closed_families.discard(track)
        else:
            self.closed_families.add(track)
        header = self.headers.get(track)
        if header is not None and header.caret is not None:
            header.caret.setChecked(is_open)
        self.canvas.lanes = self._open_lanes()
        self._refresh_corner()
        self._relayout()
        self.updateGeometry()

    def _open_lane(self, track: str) -> None:
        """A double click on a lane opens its part; a lane without a part of its own (a family) opens nothing."""
        lane = next((lane for lane in self.all_lanes if lane.track == track), None)
        if lane is not None and not lane.is_family:
            self.open_requested.emit(track)

    def _refit_lanes(self) -> None:
        # A splitter that had no width keeps no share for the column: it gets its width back once there is room.
        self._apply_header_width()
        if self._is_height_fitted and not self.canvas.is_strip:
            self._relayout()

    def _fit_header_width(self) -> None:
        """The headers do not clip texts: the column takes the width the longest asks for, never less than the mockup's.
        It is computed again when the language changes (each header reports when its texts change)."""
        fitted = max([HEADER_WIDTH] + [header.full_width() for header in self.headers.values()])
        # The column never gets narrower than its headers' controls need, with the texts elided.
        needed = max([HEADER_MIN_WIDTH] + [header.full_width(is_minimum=True) for header in self.headers.values()])
        self.header_column_holder.setMinimumWidth(min(needed, HEADER_MAX_WIDTH))
        self._header_width = self._chosen_header_width or min(fitted, HEADER_MAX_WIDTH)
        self._apply_header_width()

    def _apply_header_width(self) -> None:
        width = max(self.header_column_holder.minimumWidth(), min(HEADER_MAX_WIDTH, self._header_width))
        # While the handle is dragged the splitter owns the width (the lanes resize with it and refit their height).
        if self.header_splitter.sizes()[0] == width or self.header_splitter.handle(1).is_dragged:
            return
        total = max(self.header_splitter.width(), width + HEADER_MIN_WIDTH)
        self.header_splitter.setSizes([width, total - width])

    def header_width(self) -> int:
        """The width of the headers' column now."""
        return self.header_column_holder.width()

    def set_header_width(self, width: int, is_chosen_now: bool = False) -> None:
        """The width the person chose for the headers' column; 0 goes back to the one that fits the names.
        `is_chosen_now` (a reset on the handle) also reports it through `header_width_changed`."""
        self._chosen_header_width = max(0, int(width))
        self._fit_header_width()
        if is_chosen_now:
            self.header_width_changed.emit(self._chosen_header_width)

    def _on_header_splitter_moved(self, position: int, _index: int) -> None:
        # The handle's position is the width of the column (it starts at 0); the splitter reports it before the
        # column has its new size.
        self._chosen_header_width = self._header_width = position
        self.header_width_changed.emit(self._chosen_header_width)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_header_width()

    def set_timeline(self, duration: float, measure_times: np.ndarray, measure_numbers: np.ndarray) -> None:
        self.canvas.time_view.duration = duration
        self.canvas.time_view.set_seconds(self.canvas.time_view.seconds)
        self.canvas.measure_times = np.asarray(measure_times, dtype=np.float64)
        self.canvas.measure_numbers = np.asarray(measure_numbers, dtype=np.int32)
        self._on_view_changed()

    def set_chords(self, chords: Sequence[ChordSpan], key: Key | None) -> None:
        """The global chord row; without chords the row is not shown. The key is named in the current language."""
        self.canvas.chords = list(chords)
        self._key = key
        self.corner_chords.detail_label.setText(self._key_name())
        self._refresh_corner()
        self._relayout()

    def set_sections(self, sections: Sequence[Section]) -> None:
        """The row of the song sections; without sections the row is not shown."""
        self.canvas.sections = list(sections)
        self._refresh_corner()
        self._relayout()

    def set_loop(self, loop: tuple[float, float] | None) -> None:
        self.canvas.loop = loop
        self.canvas.update()

    def set_annotations(self, annotations: Sequence[Annotation]) -> None:
        self.canvas.annotations = list(annotations)
        self.canvas.update()

    def set_lane_mix(self, track: str, is_muted: bool, is_soloed: bool, volume_percent: int, is_mine: bool,
                     pan_percent: int = 0) -> None:
        header = self.headers.get(track)
        if header is not None:
            header.apply(is_muted, is_soloed, volume_percent, is_mine, pan_percent)

    def set_audible(self, tracks: set[str], mine_track: str, guide_percent: int | None = None) -> None:
        """Which lanes sound (the others are dimmed) and which one the person plays (tint and label). `guide_percent` is
        None with the part muted and the guide level if it sounds as a guide."""
        self.canvas.audible_tracks = set(tracks)
        self.canvas.mine_track = mine_track
        self.canvas.mine_guide_percent = guide_percent
        self.canvas.update()

    def set_levels(self, levels: dict[str, float]) -> None:
        for track, header in self.headers.items():
            header.volume.meter.set_level(levels.get(track, 0.0))

    def set_stereo_levels(self, levels: dict[str, tuple[float, float]]) -> None:
        for track, header in self.headers.items():
            header.meter.set_levels(*levels.get(track, (0.0, 0.0)))

    def reset_levels(self) -> None:
        """Explicit stop signal from the player: the meters go back to zero without falling gradually."""
        for header in self.headers.values():
            header.meter.reset()

    def set_strip(self, is_strip: bool, open_track: str = "") -> None:
        """With a part open, the strip: a thin row per lane with the open one highlighted."""
        self.canvas.is_strip = is_strip
        self.canvas.open_track = open_track if is_strip else ""
        self.top_bar.setVisible(not is_strip)
        self._refresh_corner()
        self._relayout()
        self.updateGeometry()

    def sizeHint(self) -> QSize:
        """The strip asks for the height of all its lanes; if there is no room, it shrinks (strip_minimum_height)."""
        hint = super().sizeHint()
        if self.canvas.is_strip:
            hint.setHeight(self.strip_height())
        return hint

    def hasHeightForWidth(self) -> bool:
        """The height is decided by the strip (sizeHint) or the stretch; without this, the height-for-width of some
        child beats the sizeHint and the strip ends up shorter than its lanes even with room to spare."""
        return False

    def strip_minimum_height(self) -> int:
        return self.canvas.ruler_height() + min(len(self.canvas.lanes), STRIP_MIN_LANES) * STRIP_LANE_HEIGHT

    def strip_height(self) -> int:
        """Height the strip needs to show all the lanes."""
        return self.canvas.ruler_height() + len(self.canvas.lanes) * STRIP_LANE_HEIGHT

    def refresh_lanes(self) -> None:
        """The data of some lane changed (waveform, notes, state): redraws and updates the tooltips."""
        self.canvas.clear_render_error()
        for header in self.headers.values():
            header.refresh_texts()
        self._relayout()

    # Vista -----------------------------------------------------------------------------------------------------

    def lane_height(self) -> int:
        return self.canvas.lane_height

    def set_lane_height(self, height: int, is_fitted: bool = False) -> None:
        height = int(min(max(height, MIN_LANE_HEIGHT), MAX_LANE_HEIGHT))
        self._is_height_fitted = is_fitted
        self.height_slider.blockSignals(True)
        self.height_slider.setValue(height)
        self.height_slider.blockSignals(False)
        self.canvas.lane_height = height
        self._relayout()

    def zoom(self, direction: int) -> None:
        """Zooms in (1) or out (-1) like the magnifier buttons."""
        self.canvas.zoom(ZOOM_BUTTON_FACTOR if direction > 0 else 1 / ZOOM_BUTTON_FACTOR)

    def show_whole_work(self) -> None:
        self.canvas.time_view.set_seconds(0.0)
        self.canvas.time_view.start = 0.0
        self._on_view_changed()
        self.canvas.update()

    def reset_view(self) -> None:
        """A work opens with the whole work across, the height shared and following the playhead (not saved)."""
        self._is_height_fitted = True
        self.set_following(True)
        self.canvas.set_scroll(0)
        self.show_whole_work()
        self._relayout()

    def set_mixer_open(self, is_open: bool) -> None:
        """The Mixer button follows the mixer state (no signal)."""
        self.mixer_chip.blockSignals(True)
        self.mixer_chip.setChecked(is_open)
        self.mixer_chip.blockSignals(False)

    def is_following(self) -> bool:
        return self.follow_chip.isChecked()

    def set_following(self, is_following: bool) -> None:
        self.follow_chip.setChecked(is_following)

    def _on_height_slider(self, value: int) -> None:
        self.set_lane_height(value)

    def _on_follow_toggled(self, is_following: bool) -> None:
        self.canvas.is_following = is_following

    def _fit_lane_height(self) -> None:
        """On open, the lanes share the available height (56 to 140 px)."""
        lanes = len(self.canvas.lanes)
        available = self.canvas.height() - self.canvas.ruler_height()
        if not lanes or available <= 0:
            return
        fitted = int(min(max(available // lanes, FITTED_MIN_LANE_HEIGHT), MAX_LANE_HEIGHT))
        self.height_slider.blockSignals(True)
        self.height_slider.setValue(fitted)
        self.height_slider.blockSignals(False)
        self.canvas.lane_height = fitted

    def _refresh_corner(self) -> None:
        has_chords = self.canvas.chords_row_height() > 0
        self.corner_bars.setFixedHeight(self.canvas.ruler_height() if self.canvas.is_strip else RULER_BARS_HEIGHT)
        self.corner_chords.setVisible(has_chords)
        self.corner_chords.setFixedHeight(self.canvas.chords_row_height())
        has_sections = self.canvas.sections_row_height() > 0
        self.corner_sections.setVisible(has_sections)
        self.corner_sections.setFixedHeight(self.canvas.sections_row_height())
        self.corner_bars.detail_label.setVisible(not self.canvas.is_strip)
        self.corner.setFixedHeight(self.canvas.ruler_height())

    def _relayout(self) -> None:
        if self._is_height_fitted and not self.canvas.is_strip:
            self._fit_lane_height()
        for position, lane in enumerate(self.canvas.lanes):
            self.headers[lane.track].set_layout_mode(self.canvas.height_of(position), self.canvas.is_strip)
        self.canvas.set_scroll(self.canvas.scroll_y)
        self._on_view_changed()
        self.canvas.update()

    def _on_view_changed(self) -> None:
        self._refresh_scroll_bar()
        self.place_headers()
        self._refresh_labels()

    def _refresh_scroll_bar(self) -> None:
        maximum = int(np.ceil(self.canvas.max_scroll()))
        self.scroll_bar.blockSignals(True)
        self.scroll_bar.setRange(0, maximum)
        self.scroll_bar.setPageStep(max(1, self.canvas.height() - self.canvas.ruler_height()))
        self.scroll_bar.setSingleStep(max(1, self.canvas.row_height() // 2))
        self.scroll_bar.setValue(round(self.canvas.scroll_y))
        self.scroll_bar.blockSignals(False)
        self.scroll_bar.setVisible(maximum > 0)

    def place_headers(self) -> None:
        shown = {lane.track for lane in self.canvas.lanes}
        for track, header in self.headers.items():
            header.setVisible(track in shown)
        top = -self.canvas.scroll_y
        for position, lane in enumerate(self.canvas.lanes):
            height = self.canvas.height_of(position)
            header = self.headers.get(lane.track)
            if header is not None:
                header.setGeometry(0, int(top), self.header_column.width(), height)
            top += height
        self._refresh_highlights()

    def _refresh_labels(self) -> None:
        self.height_label.setText(f"{self.canvas.lane_height} px")
        self.zoom_label.setText(translate("Multitrack", "{seconds} s").format(
            seconds=round(self.canvas.time_view.shown_seconds())))

    def _refresh_highlights(self, _track: str = "") -> None:
        for track, header in self.headers.items():
            header.set_highlight(track == self.canvas.selected_track and not self.canvas.is_strip,
                                 track == self.canvas.open_track)

    def _on_header_clicked(self, track: str) -> None:
        if self.canvas.is_strip:
            self.open_requested.emit(track)
            return
        self.canvas.selected_track = track
        self._refresh_highlights()
        self.canvas.update()

    def set_bar_layout(self, setting: str) -> None:
        """The layout of the bar (the app setting of every viewer bar); Automatic picks one for the current size."""
        self.top_bar.set_layout_setting(setting)
        self.top_bar.fit_viewer(self.width(), self.height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.top_bar.fit_viewer(self.width(), self.height())
        self._relayout()
