"""Tracks panel of the sidebar: the mixer of the separated work.

At the top the All, Without my part and Only my part shortcuts, and what sounds (the original or the track mix). One
row per track with color, icon, name, M, S, volume with its meter and the notes button; Drums and Vocals open into
their pieces and Other into the curated units. A curated family (Winds) is one track until the user splits it into its
instruments, and a section (Trumpet) one track until the user splits it into its lines; the row menu joins them again.
Below the rows, the offers to split, the questions of the doubtful units and the discarded ones (curation_widgets). At
the bottom, Optimize. The panel only shows and asks: whoever uses it (MixSection) talks to the player.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QActionGroup, QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.mixer.curation_widgets import CurationSection, SplitOffer
from zapada.app.mixer.notes_button import TrackNotesButton, TrackTranscription
from zapada.app.mixer.play_along import play_along_unavailable_text
from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton, SegmentedControl
from zapada.app.ui.data_names import candidate_name, head_name, track_name, unit_name
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, bind_call, bind_text, translate
from zapada.app.ui.panel_widgets import make_button, make_caption, panel_layout
from zapada.app.ui.reset_default import enable_reset_on_right_click, set_tooltip_keeping_reset_hint
from zapada.app.ui.track_visuals import discarded_label, node_color, node_icon, node_label, part_label
from zapada.app.ui.vertical_scroll_area import VerticalScrollArea
from zapada.audio.instrument_sounds import SoundChoice
from zapada.audio.mix_state import MixPreset, MixState, PartMode, TrackSettings, TrackSource
from zapada.audio.track_tree import TrackNode, active_preset, is_inherited_mute, track_settings, walk
from zapada.separation.curated_tracks import CuratedTracks
from zapada.separation.curation import TAXONOMY
from zapada.separation.stems import DRUMS_STEM, OTHERS_STEM, VOCALS_STEM

DEFAULT_VOLUME_PERCENT = TrackSettings().volume_percent
ROW_ICON_SIZE = 18
UNIT_ICON_SIZE = 14
CHILD_DOT_SIZE = 8
CARET_SIZE = 20
MUTE_SOLO_SIZE = QSize(22, 22)
SOURCE_BUTTON_SIZE = QSize(40, 22)
LOADING_BAR_HEIGHT = 4
VOLUME_WIDTH = 56
COMPACT_SLIDER_HEIGHT = 13
QWIDGETSIZE_MAX = 16777215


@dataclass(frozen=True)
class CurationCommand:
    """A decision about the Other curation the user can take now: the head, the action of user_decisions, the candidate
    of an answer and its text in the row menu (empty if it is in no row) and in the command palette, where it also
    says which track it is about."""

    key: str
    action: str
    choice: str | None
    menu_text: str
    palette_text: str


class TrackMeter(QWidget):
    """Thin meter under the volume: the track level (0 to 1) in its color."""

    def __init__(self, color: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.color = color
        self.level = 0.0
        self.setFixedHeight(theme.TRACK_METER_HEIGHT)

    def set_level(self, level: float) -> None:
        level = max(0.0, min(1.0, level))
        if abs(level - self.level) > 0.004:
            self.level = level
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.SURFACE_PRESSED)
        bounds = QRectF(self.rect())
        painter.drawRoundedRect(bounds, 1.5, 1.5)
        if self.level > 0:
            painter.setBrush(self.color)
            painter.drawRoundedRect(QRectF(0, 0, bounds.width() * self.level, bounds.height()), 1.5, 1.5)
        painter.end()


class TrackVolume(QWidget):
    """Track volume (0 to 100 %) with the meter below; right click goes back to the default value (100 %, or the one its
    user asks for)."""

    volume_changed = Signal(int)

    def __init__(self, color: QColor, parent: QWidget | None = None,
                 default_percent: int = DEFAULT_VOLUME_PERCENT) -> None:
        super().__init__(parent)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(default_percent)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.meter = TrackMeter(color)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.slider)
        layout.addWidget(self.meter)
        self.setFixedWidth(VOLUME_WIDTH)
        self.slider.valueChanged.connect(self._on_value_changed)
        bind_call(self, self._refresh_tooltip)
        enable_reset_on_right_click(self.slider, lambda: self.slider.setValue(default_percent), f"{default_percent} %")

    def set_compact(self, is_compact: bool) -> None:
        """Compact (the lane strip): only the slider, without meter and low, to fit in a thin row."""
        self.meter.setVisible(not is_compact)
        self.slider.setFixedHeight(COMPACT_SLIDER_HEIGHT if is_compact else QWIDGETSIZE_MAX)

    def set_volume(self, percent: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(round(percent))
        self.slider.blockSignals(False)
        self._refresh_tooltip()

    def _on_value_changed(self, value: int) -> None:
        self._refresh_tooltip()
        self.volume_changed.emit(value)

    def _refresh_tooltip(self) -> None:
        set_tooltip_keeping_reset_hint(self.slider, self.tr("Volume: {percent} %").format(percent=self.slider.value()))


def make_toggle_letter(letter: Text, object_name: str, tooltip: Text) -> QToolButton:
    button = QToolButton()
    button.setObjectName(object_name)
    button.setCheckable(True)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFixedSize(MUTE_SOLO_SIZE)
    bind_text(button, letter)
    bind_call(button, lambda: button.setToolTip(tooltip() if callable(tooltip) else tooltip))
    return button


def make_source_button() -> QToolButton:
    """The toggle that makes a track play its MIDI audio instead of its recording (checked: MIDI)."""
    button = make_toggle_letter(lambda: translate("TracksPanel", "MIDI", "track source"), "SourceButton",
                                lambda: translate("TracksPanel", "Play this track as MIDI instead of its recording"))
    button.setFixedSize(SOURCE_BUTTON_SIZE)
    return button


def make_sound_menu(parent: QWidget, choices: list[SoundChoice], current: str,
                    on_chosen: Callable[[str], None]) -> QMenu:
    """The Change sound menu of a track (in its row and in its mixer strip): its own sound and the sounds of the
    instruments of its family, the current one checked."""
    menu = QMenu(parent)
    menu.setObjectName("TrackSoundMenu")
    menu.setToolTipsVisible(True)
    group = QActionGroup(menu)
    group.setExclusive(True)
    for choice in [SoundChoice("", translate("TracksPanel", "Its own sound")), *choices]:
        action = menu.addAction(choice.name, lambda choice=choice: on_chosen(choice.id))
        action.setCheckable(True)
        action.setChecked(choice.id == current)
        group.addAction(action)
        if not choice.id:
            menu.addSeparator()
    return menu


class TrackRow(QFrame):
    """Row of a track. It emits what the user asks for; `apply` brings it up to date with the mixer state."""

    mute_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)
    volume_changed = Signal(str, int)
    source_changed = Signal(str, str)
    sound_requested = Signal(str)
    expand_toggled = Signal(str, bool)
    notes_requested = Signal(str)
    transcribe_requested = Signal(str)
    options_requested = Signal(str)

    def __init__(self, node: TrackNode, has_options: bool = False, reserves_options: bool = False,
                 parent: QWidget | None = None) -> None:
        """`reserves_options`: the row keeps the room of the options menu even without one, so M, S and volume line up
        with the rows that have it."""
        super().__init__(parent)
        self.node = node
        self.setObjectName("TrackRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        color = node_color(node)
        self.expand_button: IconButton | None = None
        if node.children:
            self.expand_button = IconButton("ph.caret-right", self._expand_tooltip, is_checkable=True,
                                            size=CARET_SIZE)
            self.expand_button.setObjectName("ExpandButton")
            self.expand_button.toggled.connect(self._on_expand_toggled)
        self.icon_label = QLabel()
        if node.parent is None:
            self.icon_label.setPixmap(node_icon(node).pixmap(QSize(ROW_ICON_SIZE, ROW_ICON_SIZE)))
            self.icon_label.setFixedSize(ROW_ICON_SIZE + 4, ROW_ICON_SIZE + 4)
        elif node.unit is not None:
            self.icon_label.setPixmap(node_icon(node).pixmap(QSize(UNIT_ICON_SIZE, UNIT_ICON_SIZE)))
            self.icon_label.setFixedSize(UNIT_ICON_SIZE + 2, UNIT_ICON_SIZE + 2)
        else:
            self.icon_label.setFixedSize(CHILD_DOT_SIZE, CHILD_DOT_SIZE)
            self.icon_label.setStyleSheet(f"background: {color.name()}; border-radius: {CHILD_DOT_SIZE // 2}px;")
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Name and detail wrap instead of being clipped: M, S, volume and notes always fit in
        # the bar width and the text reads whole. The tooltip of both repeats the whole text.
        self.name_label = QLabel()
        self.name_label.setObjectName("TrackName")
        self.name_label.setWordWrap(True)
        self.mine_badge = QLabel()
        self.mine_badge.setObjectName("MineBadge")
        self.mine_badge.hide()
        self.detail_label = QLabel()
        self.detail_label.setObjectName("TrackDetail")
        self.detail_label.setWordWrap(True)
        self.mute_button = make_toggle_letter(lambda: translate("TracksPanel", "M", "mute"), "MuteButton",
                                              lambda: translate("TracksPanel", "Mute this track"))
        self.solo_button = make_toggle_letter(lambda: translate("TracksPanel", "S", "solo"), "SoloButton",
                                              lambda: translate("TracksPanel", "Solo: hear only the soloed tracks"))
        self.source_button = make_source_button()
        # "Change sound": only while the track plays its MIDI, where it matters.
        self.sound_button = IconButton("ph.speaker-high",
                                       lambda: translate("TracksPanel", "Change the sound of this track"),
                                       size=CARET_SIZE)
        self.sound_button.setObjectName("SoundButton")
        self.sound_button.hide()
        # What the MIDI of the track is doing while its sound is prepared: it keeps playing what it played until then.
        self.loading_label = QLabel()
        self.loading_label.setObjectName("TrackDetail")
        self.loading_bar = QProgressBar()
        self.loading_bar.setObjectName("TrackLoading")
        self.loading_bar.setTextVisible(False)
        self.loading_bar.setFixedHeight(LOADING_BAR_HEIGHT)
        self.loading_bar.setRange(0, 0)
        self.loading_label.hide()
        self.loading_bar.hide()
        self.volume = TrackVolume(color)
        self.notes_button = TrackNotesButton(node.has_notes)
        # Curation options (confirm, remove, return a fold): only on the curated units and on the SW tracks with
        # something folded from Other.
        self.options_button: IconButton | None = None
        if has_options:
            self.options_button = IconButton("ph.dots-three-vertical",
                                             lambda: translate("TracksPanel", "What was found in Other"),
                                             size=CARET_SIZE)
            self.options_button.setObjectName("TrackOptions")
            self.options_button.clicked.connect(lambda: self.options_requested.emit(self.node.id))
        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(0)
        # "Play along" goes on its own line under the name: beside it, it did not fit with long names or in other
        # languages and the row would ask for more width than the bar.
        texts.addWidget(self.name_label)
        texts.addWidget(self.mine_badge, 0, Qt.AlignmentFlag.AlignLeft)
        texts.addWidget(self.detail_label)
        texts.addWidget(self.loading_label)
        texts.addWidget(self.loading_bar)
        layout = QHBoxLayout(self)
        # Each level of children is indented a bit more (those of a curated family sit under its arrow).
        indent = theme.SPACE_1 if node.parent is None else theme.SPACE_5 + (node.depth() - 1) * theme.SPACE_3
        layout.setContentsMargins(indent, 3, theme.SPACE_1, 3)
        layout.setSpacing(theme.SPACE_1)
        if self.expand_button is not None:
            layout.addWidget(self.expand_button)
        elif node.parent is None:
            layout.addSpacing(CARET_SIZE + theme.SPACE_1)
        layout.addWidget(self.icon_label)
        layout.addSpacing(2)
        layout.addLayout(texts, 1)
        layout.addWidget(self.mute_button)
        layout.addWidget(self.solo_button)
        layout.addWidget(self.source_button)
        layout.addWidget(self.sound_button)
        layout.addWidget(self.volume)
        layout.addWidget(self.notes_button)
        if self.options_button is not None:
            layout.addWidget(self.options_button)
        elif reserves_options:
            layout.addSpacing(CARET_SIZE + theme.SPACE_1)
        # The width gives the height (name or detail on 2 lines); what is left over in the panel goes to the end of the
        # list.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.mute_button.toggled.connect(lambda checked: self.mute_toggled.emit(self.node.id, checked))
        self.solo_button.toggled.connect(lambda checked: self.solo_toggled.emit(self.node.id, checked))
        self.source_button.toggled.connect(self._on_source_toggled)
        self.sound_button.clicked.connect(lambda: self.sound_requested.emit(self.node.id))
        self.volume.volume_changed.connect(lambda value: self.volume_changed.emit(self.node.id, value))
        self.notes_button.notes_requested.connect(lambda: self.notes_requested.emit(self.node.id))
        self.notes_button.transcribe_requested.connect(lambda: self.transcribe_requested.emit(self.node.id))
        enable_reset_on_right_click(self.mute_button, lambda: self.mute_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))
        enable_reset_on_right_click(self.solo_button, lambda: self.solo_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))
        enable_reset_on_right_click(self.source_button, lambda: self.source_button.setChecked(False),
                                    lambda: translate("TracksPanel", "Original"))
        self._detail: Text = ""
        bind_call(self, self._retranslate)

    def _on_source_toggled(self, is_midi: bool) -> None:
        self.source_changed.emit(self.node.id, (TrackSource.MIDI if is_midi else TrackSource.ORIGINAL).value)

    def set_loading(self, is_loading: bool, done: int = 0, total: int = 0) -> None:
        """The MIDI sound of the track is being prepared: a bar (filling with the parts done of the batch it belongs
        to once it is known, otherwise running) and its text."""
        self.loading_label.setVisible(is_loading)
        self.loading_bar.setVisible(is_loading)
        if not is_loading:
            return
        if total > 1:
            self.loading_bar.setRange(0, total)
            self.loading_bar.setValue(done)
            self.loading_label.setText(translate("TracksPanel", "Loading the MIDI sound: {done} of {total}").format(
                done=done, total=total))
        else:
            self.loading_bar.setRange(0, 0)
            self.loading_label.setText(translate("TracksPanel", "Loading the MIDI sound..."))

    def _expand_tooltip(self) -> str:
        if self.node.id == OTHERS_STEM:
            return self.tr("Show or hide the instruments found in Other")
        return self.tr("Show or hide its pieces")

    def _retranslate(self) -> None:
        self.name_label.setText(node_label(self.node))
        self.mine_badge.setText(self.tr("I play"))
        self._refresh_detail()

    def _refresh_detail(self) -> None:
        """The detail and, in the tooltip of the name and of the detail, the whole text of the row."""
        detail = self._detail() if callable(self._detail) else self._detail
        self.detail_label.setText(detail)
        self.detail_label.setVisible(bool(detail))
        full_text = "\n".join(text for text in (self.name_label.text(), detail) if text)
        self.name_label.setToolTip(full_text)
        self.detail_label.setToolTip(full_text)

    def apply(self, settings: TrackSettings, is_inherited_mute: bool, is_mine: bool, detail: Text) -> None:
        for button, value in ((self.mute_button, settings.is_muted or is_inherited_mute),
                              (self.solo_button, settings.is_soloed),
                              (self.source_button, settings.source == TrackSource.MIDI)):
            button.blockSignals(True)
            button.setChecked(value)
            button.blockSignals(False)
        self.sound_button.setVisible(settings.source == TrackSource.MIDI)
        self.mute_button.setProperty("inherited", is_inherited_mute and not settings.is_muted)
        self.mute_button.setEnabled(not is_inherited_mute)
        self.mute_button.style().polish(self.mute_button)
        self.volume.set_volume(settings.volume_percent)
        self.volume.slider.setEnabled(not (settings.is_muted or is_inherited_mute))
        self.name_label.setProperty("dimmed", settings.is_muted or is_inherited_mute)
        self.name_label.style().polish(self.name_label)
        self.setProperty("mine", is_mine)
        self.style().polish(self)
        self.mine_badge.setVisible(is_mine)
        self._detail = detail
        self._refresh_detail()

    def set_expanded(self, is_expanded: bool) -> None:
        if self.expand_button is None:
            return
        self.expand_button.blockSignals(True)
        self.expand_button.setChecked(is_expanded)
        self.expand_button.blockSignals(False)
        self._refresh_caret()

    def is_expanded(self) -> bool:
        return self.expand_button is not None and self.expand_button.isChecked()

    def _on_expand_toggled(self, is_expanded: bool) -> None:
        self._refresh_caret()
        self.expand_toggled.emit(self.node.id, is_expanded)

    def _refresh_caret(self) -> None:
        name = "ph.caret-down" if self.is_expanded() else "ph.caret-right"
        self.expand_button.setIcon(icon(name, theme.TEXT_MUTED, theme.TEXT, theme.TEXT))


class TracksPanel(QWidget):
    """What the user asks for is emitted; the state comes back through `apply_state`, the only source of truth."""

    preset_requested = Signal(object)
    mute_requested = Signal(str, bool)
    solo_requested = Signal(str, bool)
    volume_requested = Signal(str, int)
    source_requested = Signal(str, str)
    sound_requested = Signal(str, str)
    notes_requested = Signal(str)
    # The notes button of a track without notes: transcribe it, retry or, if it already runs, say where to
    # follow it.
    transcribe_requested = Signal(str)
    expanded_changed = Signal(tuple)
    optimize_requested = Signal()
    # A decision about the curation: head or SW track, action of user_decisions and the candidate of an answer.
    curation_requested = Signal(str, str, object)
    # Another sensitivity for the curation of the work (stem_curation.SENSITIVITIES).
    sensitivity_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tree: tuple[TrackNode, ...] = ()
        self.rows: dict[str, TrackRow] = {}
        self.curation: CuratedTracks | None = None
        self.splittable: dict[str, int] = {}
        self.options_menu: QMenu | None = None
        self.sound_menu: QMenu | None = None
        self._loading: tuple[frozenset[str], int, int] = (frozenset(), 0, 0)
        self._sound_choices: Callable[[str], list[SoundChoice]] = lambda track: []
        self._current_sound: Callable[[str], str] = lambda track: ""
        self.transcriptions: dict[str, TrackTranscription] = {}
        # The tracks with a lane in the multitrack: M, S and volume are in their header and the row does not repeat
        # them.
        self.lane_tracks: frozenset[str] = frozenset()
        self._state = MixState()
        self.presets = SegmentedControl()
        self.presets.setProperty("size", "large")
        self.presets.add_option(MixPreset.ALL, lambda: translate("TracksPanel", "All"),
                                lambda: translate("TracksPanel",
                                                  "Everything sounds: the original recording, with Play along off"))
        self._is_play_along_possible = True
        self.presets.add_option(MixPreset.WITHOUT_MY_PART, lambda: translate("TracksPanel", "Without my part"),
                                lambda: self._part_preset_tooltip(MixPreset.WITHOUT_MY_PART))
        self.presets.add_option(MixPreset.ONLY_MY_PART, lambda: translate("TracksPanel", "Only my part"),
                                lambda: self._part_preset_tooltip(MixPreset.ONLY_MY_PART))
        self.presets.selected.connect(lambda key: self.preset_requested.emit(MixPreset(key)))
        enable_reset_on_right_click(self.presets, lambda: self.presets.choose(MixPreset.ALL),
                                    lambda: translate("TracksPanel", "All"))
        self.source_label = make_caption("", "MixStatus")
        self.rows_widget = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_widget)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(2)
        self.curation_section = CurationSection()
        self.curation_section.answer_requested.connect(
            lambda key, choice: self.curation_requested.emit(key, "answer", choice))
        self.curation_section.decline_requested.connect(
            lambda key: self.curation_requested.emit(key, "decline", None))
        self.curation_section.split_requested.connect(lambda key: self.curation_requested.emit(key, "split", None))
        self.curation_section.recover_requested.connect(
            lambda key: self.curation_requested.emit(key, "recover", None))
        self.curation_section.sensitivity_requested.connect(self.sensitivity_requested)
        self.rows_layout.addWidget(self.curation_section)
        self.rows_layout.addStretch(1)
        self.scroll = VerticalScrollArea()
        self.scroll.setWidget(self.rows_widget)
        self.optimize_button = make_button(lambda: translate("TracksPanel", "Optimize"), self._optimize_tooltip,
                                           "ph.lightning")
        self.optimize_notice = make_caption("", "MixNotice")
        self.optimize_notice.hide()
        self.optimize_status = make_caption("", "MixStatus")
        self._optimize_state = "idle"
        layout = panel_layout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_2, theme.SPACE_3, theme.SPACE_3)
        layout.addWidget(self.presets)
        layout.addWidget(self.source_label)
        layout.addWidget(self.scroll, 1)
        self._footer_position = layout.count()
        layout.addWidget(self.optimize_notice)
        layout.addWidget(self.optimize_button)
        layout.addWidget(self.optimize_status)
        self.optimize_button.clicked.connect(self._on_optimize_clicked)
        self._is_original_active = True
        self._is_part_midi_active = False
        # Curated families the user folded in the session: they only hide rows and are not saved in the work.
        self._folded_families: set[str] = set()
        bind_call(self, self._retranslate)

    def add_footer(self, widget: QWidget) -> None:
        """A fixed strip under the track list, before Optimize (the click's)."""
        self.layout().insertWidget(self._footer_position, widget)
        self._footer_position += 1

    # Tree and state

    def set_play_along_possible(self, is_possible: bool) -> None:
        """Without Play along (a single kept track) the shortcuts that need your part are off, with the reason."""
        self._is_play_along_possible = is_possible
        for preset in (MixPreset.WITHOUT_MY_PART, MixPreset.ONLY_MY_PART):
            button = self.presets.button(preset)
            button.setEnabled(is_possible)
            button.setToolTip(self._part_preset_tooltip(preset))

    def _part_preset_tooltip(self, preset: MixPreset) -> str:
        if not self._is_play_along_possible:
            return play_along_unavailable_text()
        if preset == MixPreset.WITHOUT_MY_PART:
            return translate("TracksPanel", "Turns Play along on: your part goes quiet so you can play it")
        return translate("TracksPanel", "Only your part sounds, to learn it")

    def set_tree(self, tree: tuple[TrackNode, ...], expanded: tuple[str, ...] = (),
                 curation: CuratedTracks | None = None, splittable: dict[str, int] | None = None) -> None:
        """The rows of the work. `expanded` are the open top level tracks; a curated family (Winds) comes open unless
        the user folded it in the session. `curation` carries the questions, the discarded units and the folds;
        `splittable`, the sections with 2 or more lines that are still one track, with their number of lines."""
        for row in self.rows.values():
            self.rows_layout.removeWidget(row)
            row.deleteLater()
        self.rows = {}
        self.tree = tree
        self.curation = curation
        self.splittable = dict(splittable or {}) if curation is not None else {}
        with_options = {node.id for node in walk(tree)
                        if node.unit is not None or self._is_section_split(node) or node.id in self.splittable
                        or (curation is not None and curation.fold_of(node.id) is not None)}
        for position, node in enumerate(walk(tree)):
            row = TrackRow(node, node.id in with_options, bool(with_options))
            row.mute_toggled.connect(self.mute_requested)
            row.solo_toggled.connect(self.solo_requested)
            row.volume_changed.connect(self.volume_requested)
            row.source_changed.connect(self.source_requested)
            row.sound_requested.connect(self.show_sounds)
            row.notes_requested.connect(self.notes_requested)
            row.transcribe_requested.connect(self.transcribe_requested)
            row.expand_toggled.connect(self._on_expand_toggled)
            row.options_requested.connect(self.show_options)
            self.rows_layout.insertWidget(position, row)
            self.rows[node.id] = row
        for node in tree:
            self.rows[node.id].set_expanded(node.id in expanded)
        for node in walk(tree):
            if node.unit is not None and node.children:
                self.rows[node.id].set_expanded(node.id not in self._folded_families)
        self.curation_section.set_curation(curation, self._split_offers())
        self.set_midi_loading(*self._loading)
        self.set_transcriptions(self.transcriptions)
        self.set_lane_tracks(self.lane_tracks)
        self.set_optimize_state("idle")
        self.apply_state(self._state)

    def set_lane_tracks(self, tracks: frozenset[str]) -> None:
        """The tracks the multitrack mixes in their lane: their rows have no M, S or volume."""
        self.lane_tracks = frozenset(tracks)
        for track, row in self.rows.items():
            is_in_lane = track in self.lane_tracks
            for widget in (row.mute_button, row.solo_button, row.volume):
                widget.setVisible(not is_in_lane)
        self._retranslate()

    def set_transcriptions(self, states: dict[str, TrackTranscription]) -> None:
        """The notes button state of each track (StageSlots.transcriptions); those not listed (the drum pieces) stay as
        the tree built them."""
        self.transcriptions = states
        for track, state in states.items():
            if track in self.rows:
                self.rows[track].notes_button.set_state(state)

    def expanded(self) -> tuple[str, ...]:
        return tuple(node.id for node in self.tree if self.rows[node.id].is_expanded())

    def apply_state(self, state: MixState) -> None:
        self._state = state
        mine = state.your_part.track
        for node in walk(self.tree):
            is_mine = node.id == mine
            self.rows[node.id].apply(track_settings(state, node.id), is_inherited_mute(state, node), is_mine,
                                     self._detail_for(node, state, is_mine))
        self._refresh_children_visibility()
        preset = active_preset(state)
        if preset is None:
            self.presets.clear_selection()
        else:
            self.presets.set_current(preset)

    def set_levels(self, levels: dict) -> None:
        """Levels from 0 to 1 per track (30 times a second). A parent shows the higher of its own and its children's:
        when the children sound, the parent's file is silent and its level arrives as 0."""
        for node in self.tree:
            self._show_level(node, levels)

    def _show_level(self, node: TrackNode, levels: dict) -> float:
        level = max([float(levels.get(node.id, 0.0)), *(self._show_level(child, levels) for child in node.children)])
        self.rows[node.id].volume.meter.set_level(level)
        return level

    def set_original_active(self, is_active: bool) -> None:
        self._is_original_active = is_active
        self._retranslate()

    def set_sound_choices(self, choices: Callable[[str], list[SoundChoice]], current: Callable[[str], str]) -> None:
        """Where the Change sound menu asks for the sounds of a track and the one it has."""
        self._sound_choices, self._current_sound = choices, current

    def show_sounds(self, track: str) -> None:
        """The Change sound menu of a track: its own sound and the sounds of the instruments of its family."""
        button = self.rows[track].sound_button
        menu = make_sound_menu(self, self._sound_choices(track), self._current_sound(track),
                               lambda sound: self.sound_requested.emit(track, sound))
        if self.sound_menu is not None:
            self.sound_menu.deleteLater()
        self.sound_menu = menu
        menu.popup(button.mapToGlobal(QPoint(0, button.height())))

    def set_midi_loading(self, tracks: frozenset[str], done: int = 0, total: int = 0) -> None:
        """The tracks whose MIDI sound is being prepared show it in their row."""
        self._loading = (tracks, done, total)
        for track, row in self.rows.items():
            row.set_loading(track in tracks, done, total)

    def set_part_midi_active(self, is_active: bool) -> None:
        """The MIDI of the parts is heard (some track has the MIDI source and renders): the source label says so."""
        self._is_part_midi_active = is_active
        self._retranslate()

    # Other curation: confirm, remove and return folds from the row menu

    def show_options(self, track: str) -> None:
        """Menu of the row of a curated unit or of an SW track with something folded from Other."""
        row = self.rows[track]
        menu = QMenu(self)
        menu.setObjectName("TrackOptionsMenu")
        for command in self.row_commands(track):
            menu.addAction(command.menu_text, lambda command=command: self.request_curation(command))
        if self.options_menu is not None:
            self.options_menu.deleteLater()
        self.options_menu = menu
        button = row.options_button
        menu.popup(button.mapToGlobal(QPoint(0, button.height())))

    def _is_section_split(self, node: TrackNode) -> bool:
        """The section has its lines as tracks of their own because the user split it."""
        return (self.curation is not None and self.curation.is_section_split(node.id)
                and any(child.line for child in node.children))

    def _split_offers(self) -> tuple[SplitOffer, ...]:
        """The tracks that sound as one and can be split: the families with 2 or more instruments and the sections
        with 2 or more lines."""
        offers = []
        for node in walk(self.tree):
            if node.unit is not None and node.unit.is_family and not node.unit.is_split and len(node.unit.members) >= 2:
                offers.append(SplitOffer(node.id, lambda node=node: node_label(node), len(node.unit.members), False))
            elif node.id in self.splittable:
                offers.append(SplitOffer(node.id, lambda node=node: node_label(node), self.splittable[node.id], True))
        return tuple(offers)

    def row_commands(self, track: str) -> list[CurationCommand]:
        """What can be decided from a row menu: split a family into its instruments or a section into its lines (and
        join them again), confirm or remove a unit, and return to Other (or fold again) what an SW track has folded."""
        node = self.rows[track].node
        commands = self._split_commands(node)
        if node.unit is not None:
            name = unit_name(node.unit)
            if not node.unit.is_confirmed and not node.unit.is_doubtful:
                commands.append(CurationCommand(
                    track, "confirm", None, self.tr("Confirm: it is {name}").format(name=name),
                    self.tr("Confirm: it is {name}").format(name=name)))
            parent = part_label(self.tree, node.parent)
            commands.append(CurationCommand(
                track, "remove", None, self.tr("Remove: leave it inside {track}").format(track=parent),
                self.tr("Remove {name}: leave it inside {track}").format(name=name, track=parent)))
        fold = self.curation.fold_of(track) if self.curation is not None else None
        for head in fold.heads if fold is not None else ():
            if head.is_folded:
                text = self.tr("Return {name} to Other").format(name=discarded_label(head))
                commands.append(CurationCommand(head.key, "unfold", None, text, text))
            else:
                text = self.tr("Add {name} back to {track}").format(name=discarded_label(head), track=node_label(node))
                commands.append(CurationCommand(head.key, "fold", None, text, text))
        return commands

    def _split_commands(self, node: TrackNode) -> list[CurationCommand]:
        name = node_label(node)
        unit = node.unit
        if unit is not None and unit.is_split:
            return [CurationCommand(node.id, "join", None, self.tr("Join its instruments into one track"),
                                    self.tr("Join the instruments of {name} into one track").format(name=name))]
        if unit is not None and unit.is_family and len(unit.members) >= 2:
            return [CurationCommand(node.id, "split", None, self.tr("Split into instruments"),
                                    self.tr("Split {name} into instruments").format(name=name))]
        if self._is_section_split(node):
            return [CurationCommand(node.id, "join", None, self.tr("Join its lines into one track"),
                                    self.tr("Join the lines of {name} into one track").format(name=name))]
        if node.id in self.splittable:
            return [CurationCommand(node.id, "split", None, self.tr("Split into lines"),
                                    self.tr("Split {name} into lines").format(name=name))]
        return []

    def curation_commands(self) -> list[CurationCommand]:
        """All the curation decisions that can be taken now (for the command palette): those of each row, answering each
        question with each candidate and recovering each discarded unit that kept audio."""
        if self.curation is None:
            return []
        commands = [command for node in walk(self.tree) if self.rows[node.id].options_button is not None
                    for command in self.row_commands(node.id)]
        for unit in self.curation.questions():
            if unit.suggestion is not None:
                head = unit.suggestion.head
                commands.append(CurationCommand(
                    unit.key, "answer", TAXONOMY[head].name, "",
                    self.tr("{name}: it is {candidate}").format(name=unit_name(unit), candidate=head_name(head))))
                commands.append(CurationCommand(
                    unit.key, "decline", None, "",
                    self.tr("{name}: it is not {candidate}").format(name=unit_name(unit),
                                                                    candidate=head_name(head))))
            commands.extend(CurationCommand(
                unit.key, "answer", candidate, "",
                self.tr("{name}: it is {candidate}").format(name=unit_name(unit), candidate=candidate_name(candidate)))
                for candidate in unit.candidates)
        commands.extend(CurationCommand(head.key, "recover", None, "",
                                        self.tr("Recover {name}").format(name=discarded_label(head)))
                        for head in self.curation.discarded if head.is_recoverable)
        return commands

    def request_curation(self, command: CurationCommand) -> None:
        self.curation_requested.emit(command.key, command.action, command.choice)

    # Optimize

    def set_optimize_state(self, state: str) -> None:
        """idle (live mix), running (rendering), ready (the file sounds) or invalidated (something changed)."""
        self._optimize_state = state
        self.optimize_button.setEnabled(state != "running")
        self.optimize_notice.setVisible(state == "invalidated")
        self._retranslate()

    def _on_optimize_clicked(self) -> None:
        self.set_optimize_state("running")
        self.optimize_requested.emit()

    # Textos

    def _optimize_tooltip(self) -> str:
        return self.tr("Renders the current mix, speed and pitch to a file and plays that file: use it if the "
                       "playback stutters")

    def _detail_for(self, node: TrackNode, state: MixState, is_mine: bool) -> Text:
        if is_mine and state.is_your_part_enabled:
            if state.your_part.mode == PartMode.GUIDE:
                return lambda: translate("TracksPanel", "Low guide, {percent} %").format(
                    percent=state.your_part.guide_percent)
            return lambda: translate("TracksPanel", "Muted: you play it")
        if node.unit is not None:
            return self._unit_detail(node)
        if node.id == DRUMS_STEM and node.children:
            return lambda: translate("TracksPanel", "%n pieces", None, len(node.children))
        if node.id == VOCALS_STEM and node.children:
            return lambda: translate("TracksPanel", "Lead and backing")
        if node.id == OTHERS_STEM and node.children:
            count = sum(1 for unit in node.nodes() if unit is not node and not unit.children)
            return lambda: translate("TracksPanel", "%n instruments", None, count)
        fold = self.curation.fold_of(node.id) if self.curation is not None else None
        if fold is not None and any(head.is_folded for head in fold.heads):
            return lambda: translate("TracksPanel", "{gain} dB from Other").format(gain=f"{fold.delta_db:+.1f}")
        if node.parent is not None:
            return ""
        if node.has_notes:
            return lambda: translate("TracksPanel", "Notes ready")
        return ""

    def _unit_detail(self, node: TrackNode) -> Text:
        """what was found carries the notice until the user confirms it; a doubtful one points to its question.
        """
        unit = node.unit
        if unit.is_doubtful:
            return lambda: translate("TracksPanel", "Doubtful: see below")
        if unit.suggestion is not None:
            return lambda: translate("TracksPanel", "Name suggested: see below")
        if not unit.is_confirmed:
            return lambda: translate("TracksPanel", "Not confirmed")
        if node.children:
            return lambda: translate("TracksPanel", "%n instruments", None, len(node.children))
        if unit.is_recovered:
            return lambda: translate("TracksPanel", "Recovered by you")
        if unit.also_in:
            return lambda: translate("TracksPanel", "Also in {tracks}").format(
                tracks=", ".join(track_name(track) for track in unit.also_in))
        return ""

    def _retranslate(self) -> None:
        if self._is_part_midi_active:
            self.source_label.setText(self.tr("Each part with notes plays its MIDI with the sound of its instrument. "
                                              "M, S and volume of each part are in its lane."))
        elif self._is_original_active:
            self.source_label.setText(self.tr("Playing the original recording"))
        elif self.lane_tracks:
            self.source_label.setText(self.tr("The mix of the tracks plays. M, S and volume of each track are in its "
                                              "lane."))
        else:
            self.source_label.setText(translate("TracksPanel", "Playing the mix of the tracks"))
        texts = {
            "idle": (self.tr("Optimize"),
                     self.tr("Mixing live. If playback stutters, Optimize plays a rendered file.")),
            "running": (self.tr("Optimizing..."), self.tr("Rendering the mix to a file.")),
            "ready": (self.tr("Optimized"), self.tr("Playing the rendered file: the processor rests.")),
            "invalidated": (self.tr("Optimize again"), self.tr("Mixing live.")),
        }
        button_text, status = texts[self._optimize_state]
        self.optimize_button.setText(button_text)
        self.optimize_status.setText(status)
        self.optimize_notice.setText(self.tr("The mix, the speed or the pitch changed: the optimized file no "
                                             "longer matches and the tracks are mixed live again."))

    def _on_expand_toggled(self, track: str, is_expanded: bool) -> None:
        self._refresh_children_visibility()
        if self.rows[track].node.unit is not None:
            if is_expanded:
                self._folded_families.discard(track)
            else:
                self._folded_families.add(track)
            return
        self.expanded_changed.emit(self.expanded())

    def _refresh_children_visibility(self) -> None:
        """A child is visible if all its parents are open (a curated family, while expanded: folding it only hides the
        rows, the sound does not change)."""
        for node in walk(self.tree):
            self.rows[node.id].setVisible(all(self.rows[ancestor].is_expanded() for ancestor in node.ancestors))
