"""Tracks panel of the sidebar: the mixer of the separated work.

At the top the All, Without my part and Only my part shortcuts, and what sounds (the original or the track mix). One
row per node of the track tree with color, icon, name, M, S, volume with its meter and the notes button. A group
(vocals, the drums, a family like Brass, a section) opens into its children, indented under it, and its controls act
on its whole subtree. What the separation left in the background mix is never a row. A track whose sound is inside
its group's (a percussion instrument) is off until the group plays as MIDI. A family the user joined is one track
until the user splits it into its instruments, and a section (Trumpet) one track until the user splits it into its
lines; the row menu joins them again. Any track is renamed in place: a double click on its name, or Rename in its row
menu, opens the inline editor (`track_name_editor`), and the menu gives a renamed track its own name back. Below the
rows, the offers to split, the questions of the doubtful units and the discarded ones (curation_widgets). At the
bottom, Optimize. The panel only shows and asks: whoever uses it (MixSection) talks to the player.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QActionGroup, QColor, QPainter, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QSizePolicy,
    QSlider,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.mixer.curation_widgets import CurationSection, SplitOffer
from zapada.app.mixer.notes_button import TrackNotesButton, TrackTranscription
from zapada.app.mixer.play_along import play_along_unavailable_text
from zapada.app.mixer.source_chooser import SourceChooser, SungOffer, VoiceChoice, add_voice_entry
from zapada.app.mixer.track_name_editor import TrackNameEditor
from zapada.app.player.listening import describe_sources
from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton, SegmentedControl
from zapada.app.ui.data_names import candidate_name, head_name, instrument_name, unit_name
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, bind_call, bind_text, translate
from zapada.app.ui.panel_widgets import make_button, make_caption, panel_layout
from zapada.app.ui.reset_default import enable_reset_on_right_click, set_tooltip_keeping_reset_hint
from zapada.app.ui.track_visuals import (
    discarded_label,
    family_label,
    node_color,
    node_icon,
    track_label,
    track_label_of,
)
from zapada.app.ui.vertical_scroll_area import VerticalScrollArea
from zapada.audio.instrument_sounds import SoundChoice
from zapada.audio.mix_state import MixPreset, MixState, PartMode, TrackSettings, TrackSource
from zapada.audio.track_tree import (
    GroupKind,
    TrackNode,
    active_preset,
    is_inherited_mute,
    locking_group,
    removal_holder,
    track_settings,
    walk,
)
from zapada.separation.curated_tracks import CuratedTracks
from zapada.separation.curation import TAXONOMY
from zapada.separation.grouping import JOIN_DECISION

DEFAULT_VOLUME_PERCENT = TrackSettings().volume_percent
ROW_ICON_SIZE = 18
UNIT_ICON_SIZE = 14
CHILD_DOT_SIZE = 8
CARET_SIZE = 20
MUTE_SOLO_SIZE = QSize(22, 22)
SOURCE_BUTTON_SIZE = QSize(44, 22)
LOADING_BAR_HEIGHT = 4
VOLUME_WIDTH = 56
COMPACT_SLIDER_HEIGHT = 13
QWIDGETSIZE_MAX = 16777215


def lock_reason(group: TrackNode) -> str:
    """Why a track whose sound is inside `group`'s file (`track_tree.locking_group`) cannot be changed alone, for the
    row of the Tracks panel and the strip of the docked mixer."""
    return translate("TracksPanel", "Its sound is inside {group}: play it as MIDI to change it alone").format(
        group=track_label(group))


def locked_solo_tooltip() -> str:
    """The S of a track whose sound is inside its group's file stays available: soloing it plays it as MIDI."""
    return translate("TracksPanel", "Solo: plays this track as MIDI, because its sound is inside its group's")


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
        # Why the slider is off, if it is (the row sets it): it replaces the volume in the tooltip.
        self.lock_text: Callable[[], str] = lambda: ""
        self.slider.valueChanged.connect(self._on_value_changed)
        bind_call(self, self.refresh_tooltip)
        enable_reset_on_right_click(self.slider, lambda: self.slider.setValue(default_percent), f"{default_percent} %")

    def set_compact(self, is_compact: bool) -> None:
        """Compact (the lane strip): only the slider, without meter and low, to fit in a thin row."""
        self.meter.setVisible(not is_compact)
        self.slider.setFixedHeight(COMPACT_SLIDER_HEIGHT if is_compact else QWIDGETSIZE_MAX)

    def set_volume(self, percent: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(round(percent))
        self.slider.blockSignals(False)
        self.refresh_tooltip()

    def _on_value_changed(self, value: int) -> None:
        self.refresh_tooltip()
        self.volume_changed.emit(value)

    def refresh_tooltip(self) -> None:
        set_tooltip_keeping_reset_hint(
            self.slider, self.lock_text() or self.tr("Volume: {percent} %").format(percent=self.slider.value()))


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


def sound_choice_name(choice: SoundChoice) -> str:
    """The name of a sound in the current language: that of the catalog instrument whose sound it is."""
    return instrument_name(choice.id, choice.name)


def current_sound_name(choices: list[SoundChoice], current: str) -> str:
    """The name of the sound a track plays with: the one chosen from its family or, with its own sound, the first
    choice, which is its own instrument's."""
    chosen = next((choice for choice in choices if choice.id == current), choices[0] if choices else None)
    if chosen is None:
        return translate("TracksPanel", "Default", "sound a track has by default, on a small button")
    return sound_choice_name(chosen)


def rename_text() -> str:
    return translate("TracksPanel", "Rename")


def restore_name_text() -> str:
    return translate("TracksPanel", "Restore the original name")


def add_rename_actions(menu: QMenu, node: TrackNode, start_rename: Callable[[], None],
                       restore: Callable[[], None]) -> None:
    """Rename and, for a track the person renamed, Restore the original name: the same items in a row menu and in a
    lane menu. The editor opens once the menu has closed, so the menu does not take the keyboard back from it."""
    menu.addAction(rename_text(), lambda: QTimer.singleShot(0, start_rename))
    if node.renamed is not None:
        menu.addAction(restore_name_text(), restore)


def make_sound_menu(parent: QWidget, choices: list[SoundChoice], current: str,
                    on_chosen: Callable[[str], None], voice: VoiceChoice | None = None) -> QMenu:
    """The Change sound menu of a track (in its row and in its mixer strip): for a track with lyrics, the synthetic
    voice on top; then its own sound and the sounds of the instruments of its family, then a submenu for each other
    family with its sounds. The current one is checked."""
    menu = QMenu(parent)
    menu.setObjectName("TrackSoundMenu")
    menu.setToolTipsVisible(True)
    group = QActionGroup(menu)
    group.setExclusive(True)

    def add_choice(target: QMenu, name: str, sound: str) -> None:
        action = target.addAction(name, lambda: on_chosen(sound))
        action.setCheckable(True)
        action.setChecked(sound == current and not (voice is not None and voice.is_current))
        group.addAction(action)

    if voice is not None:
        add_voice_entry(menu, group, voice)
        menu.addSeparator()
    add_choice(menu, translate("TracksPanel", "Its own sound"), "")
    menu.addSeparator()
    for choice in (choice for choice in choices if choice.is_of_own_family):
        add_choice(menu, sound_choice_name(choice), choice.id)
    other_families = list(dict.fromkeys(choice.family for choice in choices if not choice.is_of_own_family))
    if other_families:
        menu.addSeparator()
    for family in other_families:
        submenu = menu.addMenu(family_label(family))
        submenu.setObjectName(f"TrackSoundMenu-{family}")
        submenu.setToolTipsVisible(True)
        for choice in (choice for choice in choices if choice.family == family and not choice.is_of_own_family):
            add_choice(submenu, sound_choice_name(choice), choice.id)
    return menu


class TrackRow(QFrame):
    """Row of a track. It emits what the user asks for; `apply` brings it up to date with the mixer state."""

    mute_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)
    volume_changed = Signal(str, int)
    source_changed = Signal(str, str)
    sound_requested = Signal(str)
    # "Make it sung by the synthetic voice" in the source menu of the lead vocals.
    sung_requested = Signal(str)
    expand_toggled = Signal(str, bool)
    notes_requested = Signal(str)
    transcribe_requested = Signal(str)
    options_requested = Signal(str)
    # The name the person gave the track in place (a TrackName), or None to give it back its own.
    rename_requested = Signal(str, object)

    def __init__(self, node: TrackNode, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.node = node
        self.setObjectName("TrackRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        color = node_color(node)
        # Why M, S and volume are off (the sound of a track is inside its group's): empty while they work.
        self.lock_text = ""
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
        elif node.unit is not None or node.chosen_instrument is not None:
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
        # A double click on the name renames the track in place.
        self.name_label.installEventFilter(self)
        self.name_editor: TrackNameEditor | None = None
        self.mine_badge = QLabel()
        self.mine_badge.setObjectName("MineBadge")
        self.mine_badge.hide()
        self.detail_label = QLabel()
        self.detail_label.setObjectName("TrackDetail")
        self.detail_label.setWordWrap(True)
        self.mute_button = make_toggle_letter(
            lambda: translate("TracksPanel", "M", "mute"), "MuteButton",
            lambda: self.lock_text or translate("TracksPanel", "Mute this track"))
        self.solo_button = make_toggle_letter(
            lambda: translate("TracksPanel", "S", "solo"), "SoloButton",
            lambda: locked_solo_tooltip() if self.lock_text else translate(
                "TracksPanel", "Solo: hear only the soloed tracks"))
        self.source_button = make_source_button()
        # What sounds inside its group's file has no source of its own: the group's decides.
        # Hidden, it keeps its room so that M, S and volume line up with the other rows.
        if node.is_shared and not node.children:
            policy = self.source_button.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            self.source_button.setSizePolicy(policy)
            self.source_button.hide()
        # "Change sound": while the track plays its MIDI, where it matters, and its sung lyrics (to go back to a sound).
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
        self.volume.lock_text = lambda: self.lock_text
        self.notes_button = TrackNotesButton(node.has_notes)
        # The row menu: rename the track and, on the curated units and the SW tracks with something folded from Other,
        # the curation options (confirm, remove, return a fold).
        self.options_button = IconButton("ph.dots-three-vertical",
                                         lambda: translate("TracksPanel", "Options of this track"), size=CARET_SIZE)
        self.options_button.setObjectName("TrackOptions")
        self.options_button.clicked.connect(lambda: self.options_requested.emit(self.node.id))
        texts = self.texts_layout = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(0)
        # "Play along" goes on its own line under the name: beside it, it did not fit with long names or in other
        # languages and the row would ask for more width than the bar.
        texts.addWidget(self.name_label)
        texts.addWidget(self.mine_badge, 0, Qt.AlignmentFlag.AlignLeft)
        texts.addWidget(self.detail_label)
        texts.addWidget(self.loading_label)
        texts.addWidget(self.loading_bar)
        # The controls sit at the end of the name line while the row has the width for both; in a narrower panel they
        # go to a line of their own under the name (`set_stacked`), so no text is ever cut or elided.
        self.controls = QWidget()
        controls_layout = QHBoxLayout(self.controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(theme.SPACE_1)
        for widget in (self.mute_button, self.solo_button, self.source_button, self.sound_button, self.volume,
                       self.notes_button, self.options_button):
            controls_layout.addWidget(widget)
        self.name_line = QHBoxLayout()
        self.name_line.setContentsMargins(0, 0, 0, 0)
        self.name_line.setSpacing(theme.SPACE_1)
        if self.expand_button is not None:
            self.name_line.addWidget(self.expand_button)
        elif node.parent is None:
            self.name_line.addSpacing(CARET_SIZE + theme.SPACE_1)
        self.name_line.addWidget(self.icon_label)
        self.name_line.addSpacing(2)
        self.name_line.addLayout(texts, 1)
        self.name_line.addWidget(self.controls)
        self.controls_line = QHBoxLayout()
        self.controls_line.setContentsMargins(0, 0, 0, 0)
        self.controls_line.addStretch(1)
        self.is_stacked = False
        layout = QVBoxLayout(self)
        # Each level of children is indented a bit more (those of a curated family sit under its arrow).
        indent = theme.SPACE_1 if node.parent is None else theme.SPACE_5 + (node.depth() - 1) * theme.SPACE_3
        layout.setContentsMargins(indent, 3, theme.SPACE_1, 3)
        layout.setSpacing(2)
        layout.addLayout(self.name_line)
        layout.addLayout(self.controls_line)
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
        enable_reset_on_right_click(self.source_button, self._reset_source,
                                    lambda: translate("TracksPanel", "Original"))
        self.source_chooser = SourceChooser(self.source_button,
                                            lambda value: self.source_changed.emit(self.node.id, value),
                                            lambda: self.sung_requested.emit(self.node.id))
        self._detail: Text = ""
        bind_call(self, self._retranslate)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (watched is self.name_label and event.type() == QEvent.Type.MouseButtonDblClick
                and event.button() == Qt.MouseButton.LeftButton):
            self.start_rename()
            return True
        return super().eventFilter(watched, event)

    def start_rename(self) -> None:
        """Opens the inline editor over the name, with its text selected."""
        if self.name_editor is not None:
            return
        editor = TrackNameEditor(self.name_label.text(), self)
        editor.name_chosen.connect(lambda name: self._end_rename(True, name))
        editor.cancelled.connect(lambda: self._end_rename(False, None))
        self.texts_layout.insertWidget(self.texts_layout.indexOf(self.name_label), editor)
        self.name_label.hide()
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
        if is_renamed:
            self.rename_requested.emit(self.node.id, name)

    def _on_source_toggled(self, is_midi: bool) -> None:
        if not self.source_chooser.is_active:
            self.source_changed.emit(self.node.id, (TrackSource.MIDI if is_midi else TrackSource.ORIGINAL).value)

    def _reset_source(self) -> None:
        if self.source_chooser.is_active:
            self.source_changed.emit(self.node.id, TrackSource.ORIGINAL.value)
        else:
            self.source_button.setChecked(False)

    def set_sung_offer(self, offer: SungOffer | None) -> None:
        """The track can play its lyrics sung by the synthetic voice: its source button becomes the menu of its
        sources."""
        self.source_chooser.set_offer(offer)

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
        return self.tr("Show or hide its pieces")

    def _retranslate(self) -> None:
        self.name_label.setText(track_label(self.node))
        self.name_label.setMinimumWidth(self._longest_word_width(self.name_label))
        self.mine_badge.setText(self.tr("I play"))
        self._refresh_detail()

    def _refresh_detail(self) -> None:
        """The detail and, in the tooltip of the name and of the detail, the whole text of the row."""
        detail = self._detail() if callable(self._detail) else self._detail
        self.detail_label.setText(detail)
        self.detail_label.setMinimumWidth(self._longest_word_width(self.detail_label))
        self.detail_label.setVisible(bool(detail))
        full_text = "\n".join(text for text in (self.name_label.text(), detail) if text)
        self.name_label.setToolTip(full_text)
        self.detail_label.setToolTip(full_text)

    @staticmethod
    def _longest_word_width(label: QLabel) -> int:
        label.ensurePolished()
        metrics = label.fontMetrics()
        return max((metrics.horizontalAdvance(word) for word in label.text().replace("/", "/ ").split()), default=0)

    def set_stacked(self, is_stacked: bool) -> None:
        """The controls go under the name (stacked) or at the end of its line."""
        if is_stacked == self.is_stacked:
            return
        self.is_stacked = is_stacked
        if is_stacked:
            self.name_line.removeWidget(self.controls)
            self.controls_line.addWidget(self.controls)
        else:
            self.controls_line.removeWidget(self.controls)
            self.name_line.addWidget(self.controls)
        self.updateGeometry()

    def _name_minimum_width(self) -> int:
        """The width of the name line without the controls (the line is measured with them while they are in it)."""
        width = self.name_line.minimumSize().width()
        if not self.is_stacked:
            width -= self.controls.minimumSizeHint().width() + self.name_line.spacing()
        return width

    def inline_minimum_width(self) -> int:
        """The width the row needs with its controls at the end of the name line."""
        margins = self.layout().contentsMargins()
        return (self._name_minimum_width() + self.name_line.spacing() + self.controls.minimumSizeHint().width()
                + margins.left() + margins.right())

    def minimumSizeHint(self) -> QSize:
        """The narrowest the row can be is with its controls under the name: never wider than they or the name."""
        margins = self.layout().contentsMargins()
        width = max(self._name_minimum_width(), self.controls.minimumSizeHint().width())
        return QSize(width + margins.left() + margins.right(), super().minimumSizeHint().height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        needed = self.inline_minimum_width()
        if self.is_stacked:
            # Stacking changes the row's height, which can show or hide the panel's vertical bar and so change the
            # row's width by that bar: a stacked row goes back to one line only with room for the bar as well, or a
            # width right at the edge flips it on every layout without end.
            needed += self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, self)
        self.set_stacked(event.size().width() < needed)

    def set_locked(self, reason: str) -> None:
        """M and volume of a track whose sound is inside its group's are off while that group plays its recording:
        `reason` says why, in their tooltips. Its S stays on (it plays the track as MIDI) and its source button is
        hidden."""
        self.lock_text = reason
        if reason:
            self.mute_button.setEnabled(False)
            self.volume.slider.setEnabled(False)
        set_tooltip_keeping_reset_hint(self.mute_button, reason or translate("TracksPanel", "Mute this track"))
        set_tooltip_keeping_reset_hint(
            self.solo_button, locked_solo_tooltip() if reason else translate(
                "TracksPanel", "Solo: hear only the soloed tracks"))
        self.volume.refresh_tooltip()

    def apply(self, settings: TrackSettings, is_inherited_mute: bool, is_mine: bool, detail: Text,
              lock_reason: str = "") -> None:
        for button, value in ((self.mute_button, settings.is_muted or is_inherited_mute),
                              (self.solo_button, settings.is_soloed)):
            button.blockSignals(True)
            button.setChecked(value)
            button.blockSignals(False)
        self.source_chooser.show_source(settings.source)
        is_sung = self.source_chooser.source == TrackSource.SUNG
        self.sound_button.setVisible(settings.source == TrackSource.MIDI or is_sung)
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
        self.set_locked(lock_reason)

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
    sung_requested = Signal(str)
    notes_requested = Signal(str)
    # The notes button of a track without notes: transcribe it, retry or, if it already runs, say where to
    # follow it.
    transcribe_requested = Signal(str)
    expanded_changed = Signal(tuple)
    optimize_requested = Signal()
    # A decision about the curation: head or SW track, action of user_decisions and the candidate of an answer.
    curation_requested = Signal(str, str, object)
    split_question_answered = Signal(bool)
    # Another sensitivity for the curation of the work (stem_curation.SENSITIVITIES).
    sensitivity_requested = Signal(str)
    # The name the person gave a track (a TrackName), or None to give it back its own.
    rename_requested = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tree: tuple[TrackNode, ...] = ()
        self.rows: dict[str, TrackRow] = {}
        # The tracks whose lyrics the synthetic voice can sing, with what it can do for each (`set_sung_offers`).
        self._sung_offers: dict[str, SungOffer] = {}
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
        self.curation_section.split_question_answered.connect(self.split_question_answered)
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
        # What the tracks play (`set_sources`): MIDI count, track count, sung count and whether the mix changed.
        self._sources = (0, 0, 0, False)
        # Curated families the user folded in the session: they only hide rows and are not saved in the work.
        self._folded_families: set[str] = set()
        # The questions shown last (the split question and the units asked): a new one makes the list scroll once to
        # the first question, which may be hidden when it appears.
        self._shown_questions: frozenset[str] = frozenset()
        self._is_question_unseen = False
        bind_call(self, self._retranslate)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._is_question_unseen:
            QTimer.singleShot(0, self, self._reveal_first_question)

    def _reveal_first_question(self) -> None:
        """The questions appear below the rows, where the list may cut them: when a new one appears, the list scrolls
        once so that the whole first card (the split question asked once per work, or else the first unit asked, such
        as a suggested name), with its buttons, is in view. A later rebuild or the person's scrolling is left alone."""
        card = self.curation_section.first_question_card()
        if not self._is_question_unseen or card is None or not card.isVisible():
            return
        self._is_question_unseen = False
        self.scroll.ensureWidgetVisible(card, 0, theme.SPACE_2)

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
        for position, node in enumerate(walk(tree)):
            row = TrackRow(node)
            row.mute_toggled.connect(self.mute_requested)
            row.solo_toggled.connect(self.solo_requested)
            row.volume_changed.connect(self.volume_requested)
            row.source_changed.connect(self.source_requested)
            row.sung_requested.connect(self.sung_requested)
            row.set_sung_offer(self._sung_offers.get(node.id))
            row.sound_requested.connect(self.show_sounds)
            row.notes_requested.connect(self.notes_requested)
            row.transcribe_requested.connect(self.transcribe_requested)
            row.expand_toggled.connect(self._on_expand_toggled)
            row.options_requested.connect(self.show_options)
            row.rename_requested.connect(self.rename_requested)
            self.rows_layout.insertWidget(position, row)
            self.rows[node.id] = row
        for node in tree:
            self.rows[node.id].set_expanded(node.id in expanded)
        for node in walk(tree):
            if self._is_session_fold(node):
                self.rows[node.id].set_expanded(node.id not in self._folded_families)
        self.curation_section.set_curation(curation, self._split_offers(), tree)
        questions = self.curation_section.question_keys()
        if not questions:
            self._is_question_unseen = False
        elif questions - self._shown_questions:
            self._is_question_unseen = True
            QTimer.singleShot(0, self, self._reveal_first_question)
        self._shown_questions = questions
        self.set_midi_loading(*self._loading)
        self.set_transcriptions(self.transcriptions)
        self.set_lane_tracks(self.lane_tracks)
        self.set_optimize_state("idle")
        self.apply_state(self._state)

    @staticmethod
    def _is_session_fold(node: TrackNode) -> bool:
        """A group the user opens and folds in the session without it being saved in the work: a curated family and
        every group inside another (the percussion beside a drum kit). They come open."""
        return bool(node.children) and (node.unit is not None or node.parent is not None)

    def set_lane_tracks(self, tracks: frozenset[str]) -> None:
        """The tracks the multitrack mixes in their lane: the rows of the single tracks among them have no M, S or
        volume (`is_mixed_in_lane`)."""
        self.lane_tracks = frozenset(tracks)
        for track, row in self.rows.items():
            is_in_lane = self.is_mixed_in_lane(track)
            for widget in (row.mute_button, row.solo_button, row.volume):
                widget.setVisible(not is_in_lane)
        self._retranslate()

    def is_mixed_in_lane(self, track: str) -> bool:
        """Whether the row's M, S and volume are only in its multitrack lane: a single track with a lane. A group keeps
        them in its row, where its children fold, whether it has a lane of its own (the drums with their pieces or
        percussion instruments) or a group row in the multitrack (Vocals, a family)."""
        row = self.rows.get(track)
        return track in self.lane_tracks and row is not None and not row.node.children

    def set_transcriptions(self, states: dict[str, TrackTranscription]) -> None:
        """The notes button state of each track (StageSlots.transcriptions); those not listed (the drum pieces) stay as
        the tree built them."""
        self.transcriptions = states
        for track, state in states.items():
            if track in self.rows:
                self.rows[track].notes_button.set_state(state)

    def expanded(self) -> tuple[str, ...]:
        return tuple(node.id for node in self.tree if self.rows[node.id].is_expanded())

    def set_sung_offers(self, offers: dict[str, SungOffer]) -> None:
        """What the synthetic voice can do for each track that has lyrics to sing; the others keep the MIDI toggle."""
        self._sung_offers = dict(offers)
        for track, row in self.rows.items():
            row.set_sung_offer(self._sung_offers.get(track))

    def apply_state(self, state: MixState) -> None:
        self._state = state
        mine = state.your_part.track
        for node in walk(self.tree):
            is_mine = node.id == mine
            self.rows[node.id].apply(track_settings(state, node.id), is_inherited_mute(state, node), is_mine,
                                     self._detail_for(node, state, is_mine), self._lock_reason(node, state))
        self._refresh_children_visibility()
        preset = active_preset(state)
        if preset is None:
            self.presets.clear_selection()
        else:
            self.presets.set_current(preset)

    def _lock_reason(self, node: TrackNode, state: MixState) -> str:
        group = locking_group(self.tree, node, state)
        return "" if group is None else lock_reason(group)

    def set_levels(self, levels: dict) -> None:
        """Levels from 0 to 1 per track (30 times a second). A parent shows the higher of its own and its children's:
        when the children sound, the parent's file is silent and its level arrives as 0."""
        for node in self.tree:
            self._show_level(node, levels)

    def _show_level(self, node: TrackNode, levels: dict) -> float:
        level = max([float(levels.get(node.id, 0.0)), *(self._show_level(child, levels) for child in node.children)])
        self.rows[node.id].volume.meter.set_level(level)
        return level

    def set_sources(self, midi_count: int, track_count: int, sung_count: int, is_mixed: bool) -> None:
        """What the tracks play, said with the same words as the viewer header and the Audio panel: their recording,
        MIDI for some or all of them, or the recording with the user's mix."""
        self._sources = (midi_count, track_count, sung_count, is_mixed)
        self._retranslate()

    def set_sound_choices(self, choices: Callable[[str], list[SoundChoice]], current: Callable[[str], str]) -> None:
        """Where the Change sound menu asks for the sounds of a track and the one it has."""
        self._sound_choices, self._current_sound = choices, current

    def show_sounds(self, track: str) -> None:
        """The Change sound menu of a track: its own sound and the sounds of the instruments of its family."""
        button = self.rows[track].sound_button
        offer = self._sung_offers.get(track)
        voice = None if offer is None else VoiceChoice(
            offer, self.rows[track].source_chooser.source == TrackSource.SUNG,
            lambda: self.source_requested.emit(track, TrackSource.SUNG.value) if offer.is_ready
            else self.sung_requested.emit(track))
        menu = make_sound_menu(self, self._sound_choices(track), self._current_sound(track),
                               lambda sound: self.sound_requested.emit(track, sound), voice)
        if self.sound_menu is not None:
            self.sound_menu.deleteLater()
        self.sound_menu = menu
        menu.popup(button.mapToGlobal(QPoint(0, button.height())))

    def set_midi_loading(self, tracks: frozenset[str], done: int = 0, total: int = 0) -> None:
        """The tracks whose MIDI sound is being prepared show it in their row."""
        self._loading = (tracks, done, total)
        for track, row in self.rows.items():
            row.set_loading(track in tracks, done, total)

    # Other curation: confirm, remove and return folds from the row menu

    def show_options(self, track: str) -> None:
        """Menu of a row: the curation commands of a curated unit or of an SW track with something folded from Other,
        then Rename and, for a renamed track, its own name back."""
        row = self.rows[track]
        menu = QMenu(self)
        menu.setObjectName("TrackOptionsMenu")
        for command in self.row_commands(track):
            menu.addAction(command.menu_text, lambda command=command: self.request_curation(command))
        if not menu.isEmpty():
            menu.addSeparator()
        add_rename_actions(menu, row.node, row.start_rename, lambda: self.rename_requested.emit(track, None))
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
        """The tracks that sound as one and can be split: the families the user joined and the sections with 2 or more
        lines that are not clean. A family the separation tells apart is split by itself and asks nothing."""
        offers = []
        for node in walk(self.tree):
            if (node.unit is not None and node.unit.is_family and not node.unit.is_split
                    and node.unit.split_decision == JOIN_DECISION and len(node.unit.members) >= 2):
                offers.append(SplitOffer(node.id, lambda node=node: track_label(node), len(node.unit.members), False))
            elif node.id in self.splittable:
                offers.append(SplitOffer(node.id, lambda node=node: track_label(node), self.splittable[node.id], True))
        return tuple(offers)

    def row_commands(self, track: str) -> list[CurationCommand]:
        """What can be decided from a row menu: split a family into its instruments or a section into its lines (and
        join them again), confirm or remove a unit, and return to the background mix (or fold again) what an SW
        track has folded."""
        node = self.rows[track].node
        commands = self.split_commands(node)
        if node.unit is not None:
            name = unit_name(node.unit)
            if not node.unit.is_confirmed and not node.unit.is_doubtful:
                commands.append(CurationCommand(
                    track, "confirm", None, self.tr("Confirm: it is {name}").format(name=name),
                    self.tr("Confirm: it is {name}").format(name=name)))
            holder = removal_holder(self.tree, node, self.curation.grouping)
            if holder is None:
                # A top-level unit (or the member of a family that gives way to its other one) leaves its sound in
                # the background mix when removed.
                commands.append(CurationCommand(
                    track, "remove", None, self.tr("Remove: leave it in the background mix"),
                    self.tr("Remove {name}: leave it in the background mix").format(name=name)))
            else:
                parent = track_label(holder)
                commands.append(CurationCommand(
                    track, "remove", None, self.tr("Remove: leave it inside {track}").format(track=parent),
                    self.tr("Remove {name}: leave it inside {track}").format(name=name, track=parent)))
        fold = self.curation.fold_of(track) if self.curation is not None else None
        for head in fold.heads if fold is not None else ():
            if head.is_folded:
                text = self.tr("Return {name} to the background mix").format(name=discarded_label(head))
                commands.append(CurationCommand(head.key, "unfold", None, text, text))
            else:
                text = self.tr("Add {name} back to {track}").format(name=discarded_label(head), track=track_label(node))
                commands.append(CurationCommand(head.key, "fold", None, text, text))
        return commands

    def split_commands(self, node: TrackNode) -> list[CurationCommand]:
        """Split or Join of a family or a section, with the same wording wherever it is offered (the row menu and the
        header menu of the multitrack lane); empty for a track that is neither."""
        name = track_label(node)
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
        commands = [command for node in walk(self.tree) for command in self.row_commands(node.id)]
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
        if node.children:
            return self._group_detail(node)
        fold = self.curation.fold_of(node.id) if self.curation is not None else None
        if fold is not None and any(head.is_folded for head in fold.heads):
            return lambda: translate("TracksPanel", "{gain} dB from the background mix").format(
                gain=f"{fold.delta_db:+.1f}")
        if node.parent is not None:
            return ""
        if node.has_notes:
            return lambda: translate("TracksPanel", "Notes ready")
        return ""

    @staticmethod
    def _group_detail(node: TrackNode) -> Text:
        """What a group holds, by its kind: lead and backing voices, the pieces of a kit, the instruments of a
        percussion set or a family, the lines of a section."""
        count = len(node.children)
        if node.group_kind == GroupKind.VOICES:
            return lambda: translate("TracksPanel", "Lead and backing")
        if node.group_kind == GroupKind.DRUM_KIT:
            return lambda: translate("TracksPanel", "%n pieces", None, count)
        if node.group_kind == GroupKind.SECTION:
            return lambda: translate("TracksPanel", "%n lines", None, count)
        return lambda: translate("TracksPanel", "%n instruments", None, count)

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
        if unit.is_recovered:
            return lambda: translate("TracksPanel", "Recovered by you")
        if unit.also_in:
            return lambda: translate("TracksPanel", "Also in {tracks}").format(
                tracks=", ".join(track_label_of(self.tree, track) for track in unit.also_in))
        return ""

    def _retranslate(self) -> None:
        summary = describe_sources(*self._sources)
        if not summary:
            summary = self.tr("Playing the original recording")
        elif self.lane_tracks:
            lanes = self.tr("M, S and volume of each track are in its lane.")
            summary = f"{summary} {lanes}"
        self.source_label.setText(summary)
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
        if self._is_session_fold(self.rows[track].node):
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
