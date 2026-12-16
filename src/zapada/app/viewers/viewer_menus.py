"""Stage menus: Viewer and Part.

The Viewer menu lists first the native viewer of the part and then, under "Read in another instrument", the others;
the one that does not fit that part shows disabled with its reason. The Part menu lists the tracks of the work
(`parts.Part`) with the icon of their suggested instrument, the instrument, whether it has notes and, if it has none
and it can, "Transcribe"; it is a floating panel like the I play one.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QMouseEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QVBoxLayout, QWidget

from zapada.app.shortcuts import SHORTCUTS_BY_ID, display_keys
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import theme
from zapada.app.ui.controls import small_button
from zapada.app.ui.data_names import instrument_name as translated_instrument_name
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_text, bind_tooltip, translate
from zapada.app.ui.track_visuals import instrument_icon, track_caption, track_color, track_icon, track_label
from zapada.app.viewers.viewer_catalog import (
    BASS_VIEWER,
    BOWED_VIEWER,
    DRUM_VIEWER,
    GUITAR_VIEWER,
    KARAOKE_VIEWER,
    PERCUSSION_VIEWER,
    PIANO_VIEWER,
    REASON_ALREADY_SHOWN,
    REASON_NEEDS_HITS,
    REASON_NEEDS_PITCHES,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    UKULELE_VIEWER,
    VOICE_VIEWER,
    ReadAsGroup,
    ViewerChoice,
    find_instrument,
    instrument_family,
    is_main_part,
)
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    HARMONICA_VIEWER,
    PIANO_ACCORDION_VIEWER,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
)
from zapada.audio.track_tree import TrackNode
from zapada.errors import ErrorInfo
from zapada.works.parts import Part

VIEWER_LABELS = {
    PIANO_VIEWER: lambda: translate("Viewers", "Piano"),
    STAFF_VIEWER: lambda: translate("Viewers", "Staff"),
    ROLL_VIEWER: lambda: translate("Viewers", "Roll"),
    TABLATURE_VIEWER: lambda: translate("Viewers", "Tablature"),
    GUITAR_VIEWER: lambda: translate("Viewers", "Guitar"),
    BASS_VIEWER: lambda: translate("Viewers", "Bass"),
    UKULELE_VIEWER: lambda: translate("Viewers", "Ukulele"),
    BOWED_VIEWER: lambda: translate("Viewers", "Bowed strings"),
    WOODWIND_VIEWER: lambda: translate("Viewers", "Keys"),
    VALVES_VIEWER: lambda: translate("Viewers", "Valves"),
    SLIDE_VIEWER: lambda: translate("Viewers", "Slide"),
    HARMONICA_VIEWER: lambda: translate("Viewers", "Harmonica"),
    BANDONEON_VIEWER: lambda: translate("Viewers", "Bandoneon"),
    BUTTON_ACCORDION_VIEWER: lambda: translate("Viewers", "Button accordion"),
    PIANO_ACCORDION_VIEWER: lambda: translate("Viewers", "Piano accordion"),
    DRUM_VIEWER: lambda: translate("Viewers", "Drums"),
    PERCUSSION_VIEWER: lambda: translate("Viewers", "Percussion"),
    VOICE_VIEWER: lambda: translate("Viewers", "Voice"),
    KARAOKE_VIEWER: lambda: translate("Viewers", "Karaoke"),
}
VIEWER_INSTRUMENTS = {PIANO_VIEWER: ("piano", "keyboard"), STAFF_VIEWER: ("staff", "generic"),
                      ROLL_VIEWER: ("roll", "generic"), TABLATURE_VIEWER: ("tablature", "generic"),
                      GUITAR_VIEWER: (GUITAR_VIEWER, "fretted"), BASS_VIEWER: (BASS_VIEWER, "fretted"),
                      UKULELE_VIEWER: (UKULELE_VIEWER, "fretted"), BOWED_VIEWER: (BOWED_VIEWER, "bowed"),
                      WOODWIND_VIEWER: ("alto-sax", "woodwind"), VALVES_VIEWER: ("trumpet-bb", "brass"),
                      SLIDE_VIEWER: ("trombone-tenor", "brass"), HARMONICA_VIEWER: ("diatonic-harmonica", "harmonica"),
                      BANDONEON_VIEWER: ("bandoneon", "keyboard"),
                      BUTTON_ACCORDION_VIEWER: ("button-accordion", "keyboard"),
                      PIANO_ACCORDION_VIEWER: ("piano-accordion", "keyboard"),
                      DRUM_VIEWER: ("drum-kit", "percussion"), PERCUSSION_VIEWER: ("percussion", "percussion"),
                      VOICE_VIEWER: ("voice", "voice")}
# Viewers without an instrument sheet: their icon is one of the interface.
VIEWER_ICON_NAMES = {KARAOKE_VIEWER: "ph.text-aa"}
PART_ICON_SIZE = 22
PART_MENU_WIDTH = 420


def viewer_label(viewer: str) -> str:
    return VIEWER_LABELS[viewer]()


def viewer_icon(viewer: str) -> QIcon:
    if viewer in VIEWER_ICON_NAMES:
        return icon(VIEWER_ICON_NAMES[viewer], theme.TEXT)
    instrument_id, family = VIEWER_INSTRUMENTS[viewer]
    return instrument_icon(instrument_id, family, theme.TEXT)


def viewer_reason_text(reason: str) -> str:
    texts = {
        REASON_NEEDS_PITCHES: lambda: translate("Viewers", "this part has no pitches to read here"),
        REASON_NEEDS_HITS: lambda: translate("Viewers", "this part has no drum hits to read here"),
        REASON_ALREADY_SHOWN: lambda: translate("Viewers", "already on the stage"),
    }
    return texts[reason]()


def instrument_name(instrument_id: str) -> str:
    instrument = find_instrument(instrument_id)
    return translated_instrument_name(instrument_id, instrument.name) if instrument is not None else instrument_id


def part_color(part: Part) -> QColor:
    """The color of a part: that of its catalog family if it is a curated unit, that of its section if it is a line of
    a split section, and that of its track otherwise."""
    if part.family:
        return theme.FAMILY_COLORS.get(part.family, theme.TEXT_MUTED)
    return track_color(part.section if part.line else part.track)


def part_notes_color(part: Part | None) -> QColor:
    """The color a viewer paints the notes of a part with, the same on screen and in the exported video: the right
    hand's for the main part (whose notes are colored by hand), the part's own color for the others."""
    return QColor(theme.RIGHT_HAND) if is_main_part(part) else part_color(part)


def part_icon(part: Part) -> QIcon:
    """The icon of a part: the catalog instrument the person renamed its track to, otherwise its sheet's."""
    chosen = part.node.chosen_instrument if part.node is not None else None
    instrument = chosen or part.instrument
    return instrument_icon(instrument, instrument_family(instrument), part_color(part))


@dataclass(frozen=True)
class PartRowState:
    """What a row of the Part menu shows: the part, whether it is the one shown and whether a job already transcribes
    it."""

    part: Part
    is_current: bool
    is_transcribing: bool
    depth: int = 0  # how many of its families it goes in under (Lead vocal under Vocals)


@dataclass(frozen=True)
class PartTitleState:
    """A family the Part menu shows only as the title of its children, because it is not a part itself (Vocals when
    it is split into lead and backing)."""

    track: str
    depth: int = 0
    node: TrackNode | None = None


def part_status_text(state: PartRowState) -> str:
    part = state.part
    if state.is_transcribing:
        return translate("Viewers", "Transcribing...")
    if part.has_notes:
        return translate("Viewers", "Has notes")
    if part.reason:
        return error_text(ErrorInfo(part.reason, {"track": track_label(part)}))
    return translate("Viewers", "No notes yet")


STAGE_PART_LABELS = {
    "video": lambda: translate("Viewers", "Video"),
    "keyboard": lambda: translate("Viewers", "Keyboard"),
    "roll": lambda: translate("Viewers", "Notes"),
}


@dataclass(frozen=True)
class StagePartChoice:
    """A part of the stage that can be closed with its X (the video, or the keyboard or the notes of the piano
    viewer) and whether it shows now."""

    part: str
    is_shown: bool


class ViewerMenu(QMenu):
    """Viewer menu of a stage slot: the viewers and, below, the parts of the stage that are shown or hidden."""

    viewer_chosen = Signal(str)
    part_toggled = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ViewerMenu")

    def set_choices(self, choices: list[ViewerChoice], current: str | None,
                    parts: tuple[StagePartChoice, ...] = ()) -> None:
        self.clear()
        for position, choice in enumerate(choices):
            if position == 1:
                # Fusion draws QMenu sections without their text: the title goes as a disabled option.
                self.addSeparator()
                self.addAction(translate("Viewers", "Read in another instrument")).setEnabled(False)
            text = viewer_label(choice.viewer)
            if choice.is_native:
                text = translate("Viewers", "{viewer} (its own viewer)").format(viewer=text)
            if choice.reason:
                text = f"{text}: {viewer_reason_text(choice.reason)}"
            action = self.addAction(viewer_icon(choice.viewer), text)
            action.setCheckable(True)
            action.setChecked(choice.viewer == current)
            if choice.viewer == current:
                font = action.font()
                font.setBold(True)
                action.setFont(font)
            action.setEnabled(choice.is_available)
            action.setData(choice.viewer)
            action.triggered.connect(lambda _checked=False, viewer=choice.viewer: self.viewer_chosen.emit(viewer))
        if parts:
            self.addSeparator()
            self.addAction(translate("Viewers", "Parts on the stage")).setEnabled(False)
        for choice in parts:
            keys = display_keys(SHORTCUTS_BY_ID[f"toggle_{choice.part}"])
            action = self.addAction(icon(SHORTCUTS_BY_ID[f"toggle_{choice.part}"].icon, theme.TEXT),
                                    f"{STAGE_PART_LABELS[choice.part]()}\t{keys}")
            action.setCheckable(True)
            action.setChecked(choice.is_shown)
            action.setData(f"part:{choice.part}")
            action.triggered.connect(lambda _checked=False, part=choice.part: self.part_toggled.emit(part))

    def add_read_as(self, read_as_menu: QMenu) -> None:
        """The "View as" submenu: the part read as any instrument of the catalog, in that instrument's viewer."""
        self.addSeparator()
        read_as_menu.setTitle(translate("Viewers", "View as another instrument"))
        read_as_menu.setIcon(icon("ph.music-notes", theme.TEXT))
        action = self.addMenu(read_as_menu)
        action.setData("read-as")

    def action_for(self, viewer: str):
        return next((action for action in self.actions() if action.data() == viewer), None)

    def part_action_for(self, part: str):
        return self.action_for(f"part:{part}")


READ_AS_GROUP_LABELS = {
    "keyboards": lambda: translate("Viewers", "Keyboards"),
    "strings": lambda: translate("Viewers", "Strings"),
    "winds": lambda: translate("Viewers", "Woodwinds"),
    "brass": lambda: translate("Viewers", "Brass"),
    "voice": lambda: translate("Viewers", "Voice"),
}


class ReadAsMenu(QMenu):
    """The "View as" picker of a viewer bar: every pitched instrument of the catalog in one submenu per family
    (keyboards, strings, woodwinds, brass, voice); the one the part is read as shows checked."""

    instrument_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ReadAsMenu")

    def set_groups(self, groups: tuple[ReadAsGroup, ...], current: str) -> None:
        self.clear()
        for group in groups:
            submenu = self.addMenu(READ_AS_GROUP_LABELS[group.group]())
            submenu.setObjectName(f"ReadAs-{group.group}")
            is_current_group = any(instrument.id == current for instrument in group.instruments)
            submenu.menuAction().setData(group.group)
            if is_current_group:
                font = submenu.menuAction().font()
                font.setBold(True)
                submenu.menuAction().setFont(font)
            for instrument in group.instruments:
                action = submenu.addAction(instrument_icon(instrument.id, instrument.family, theme.TEXT),
                                           instrument_name(instrument.id))
                action.setCheckable(True)
                action.setChecked(instrument.id == current)
                action.setData(instrument.id)
                action.triggered.connect(
                    lambda _checked=False, instrument_id=instrument.id: self.instrument_chosen.emit(instrument_id))

    def group_menu(self, group: str) -> QMenu | None:
        action = next((action for action in self.actions() if action.data() == group), None)
        return None if action is None else action.menu()


# How far a part goes in under its family in the Part menu.
PART_INDENT = 18


class PartTitle(QFrame):
    """The title of a family in the Part menu: its icon and name, not clickable."""

    def __init__(self, state: PartTitleState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PartTitle")
        self.track = state.track
        self.icon_label = QLabel()
        self.icon_label.setPixmap(track_icon(state.track).pixmap(QSize(PART_ICON_SIZE, PART_ICON_SIZE)))
        self.name_label = QLabel()
        self.name_label.setObjectName("Caption")
        bind_text(self.name_label, lambda: track_label(state.node or TrackNode(state.track)))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2 + PART_INDENT * state.depth, theme.SPACE_1, theme.SPACE_2, 0)
        layout.setSpacing(theme.SPACE_2)
        # The width of the check column of the rows plus its gap (a layout adds no spacing next to a spacer), so the
        # icon of the title lines up with the icons of the rows.
        layout.addSpacing(18 + theme.SPACE_2)
        layout.addWidget(self.icon_label)
        layout.addWidget(self.name_label, 1)


class PartRow(QFrame):
    """A part in the Part menu: click to see it; "Transcribe" queues its transcription."""

    chosen = Signal(str)
    transcribe_requested = Signal(str)

    def __init__(self, state: PartRowState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PartRow")
        self.setProperty("current", state.is_current)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        part = state.part
        self.track = part.track
        self.icon_label = QLabel()
        self.icon_label.setPixmap(part_icon(part).pixmap(QSize(PART_ICON_SIZE, PART_ICON_SIZE)))
        self.name_label = QLabel()
        bind_text(self.name_label, lambda: track_label(part))
        self.name_label.setObjectName("PartName")
        self.instrument_label = QLabel()
        bind_text(self.instrument_label, lambda: track_caption(part))
        self.instrument_label.setVisible(bool(track_caption(part)))
        self.instrument_label.setObjectName("Caption")
        names = QVBoxLayout()
        names.setContentsMargins(0, 0, 0, 0)
        names.setSpacing(0)
        names.addWidget(self.name_label)
        names.addWidget(self.instrument_label)
        self.status_label = QLabel(part_status_text(state))
        self.status_label.setObjectName("Caption")
        self.check_label = QLabel()
        if state.is_current:
            self.check_label.setPixmap(icon("ph.check", theme.ACCENT_TEXT).pixmap(QSize(16, 16)))
        self.check_label.setFixedWidth(18)
        self.transcribe_button = small_button(lambda: translate("Viewers", "Transcribe"),
                                              "ph.music-notes")
        bind_tooltip(self.transcribe_button, lambda: translate(
            "Viewers", "Transcribe this part (it runs in the Jobs panel)"))
        self.transcribe_button.setVisible(not part.has_notes and part.can_transcribe and not state.is_transcribing)
        self.transcribe_button.clicked.connect(lambda: self.transcribe_requested.emit(self.track))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2 + PART_INDENT * state.depth, theme.SPACE_1, theme.SPACE_2,
                                  theme.SPACE_1)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.check_label)
        layout.addWidget(self.icon_label)
        layout.addLayout(names, 1)
        layout.addWidget(self.status_label)
        layout.addWidget(self.transcribe_button)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.chosen.emit(self.track)
            return
        super().mouseReleaseEvent(event)


class PartMenu(QFrame):
    """Part menu of a stage slot: a floating panel like the I play one (rows with their own button, which a QMenu
    does not keep open), with the title and one row per part, in the tree of the Tracks panel: each child indented
    under its family, and a family that is not a part as a title."""

    part_chosen = Signal(str)
    transcribe_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumWidth(PART_MENU_WIDTH)
        self.rows: dict[str, PartRow] = {}
        self.family_titles: dict[str, PartTitle] = {}
        self.title = QLabel()
        self.title.setObjectName("SectionTitle")
        bind_text(self.title, lambda: translate("Viewers", "Part"))
        self.rows_layout = QVBoxLayout()
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.title)
        layout.addLayout(self.rows_layout)

    def set_rows(self, states: Sequence[PartRowState | PartTitleState]) -> None:
        for row in [*self.rows.values(), *self.family_titles.values()]:
            self.rows_layout.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.rows = {}
        self.family_titles = {}
        for state in states:
            if isinstance(state, PartTitleState):
                title = PartTitle(state, self)
                self.rows_layout.addWidget(title)
                self.family_titles[state.track] = title
                continue
            row = PartRow(state, self)
            row.chosen.connect(self._on_chosen)
            row.transcribe_requested.connect(self._on_transcribe)
            self.rows_layout.addWidget(row)
            self.rows[state.part.track] = row
        self.adjustSize()

    def popup(self, position: QPoint) -> None:
        """Opens with its top left corner at `position` (global), inside the screen."""
        self.adjustSize()
        screen = self.screen().availableGeometry() if self.screen() is not None else None
        if screen is not None:
            position = QPoint(min(position.x(), screen.right() - self.width()),
                              min(position.y(), screen.bottom() - self.height()))
        self.move(position)
        self.show()
        self.setFocus()

    def _on_chosen(self, track: str) -> None:
        self.close()
        self.part_chosen.emit(track)

    def _on_transcribe(self, track: str) -> None:
        self.close()
        self.transcribe_requested.emit(track)
