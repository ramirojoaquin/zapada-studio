"""Menús del escenario: Visor (VIS-04) y Parte (VIS-05).

El menú Visor lista primero el visor nativo de la parte y después, bajo "Read in another instrument", los demás; el
que no sirve para esa parte sale apagado con su motivo. El menú Parte lista las pistas de la obra (`parts.Part`) con
el ícono de su instrumento sugerido, el instrumento, si tiene notas y, si no las tiene y se puede, "Transcribe"; es un
panel flotante como el de Yo toco.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QMouseEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QVBoxLayout, QWidget

from zapada.app.shortcuts import SHORTCUTS_BY_ID, display_keys
from zapada.app.tasks.error_messages import error_text
from zapada.app.tasks.job_widgets import small_button
from zapada.app.ui import theme
from zapada.app.ui.data_names import instrument_name as translated_instrument_name
from zapada.app.ui.data_names import unit_name
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_text, bind_tooltip
from zapada.app.ui.track_visuals import instrument_icon, track_color, track_label
from zapada.app.viewers.viewer_catalog import (
    BASS_VIEWER,
    BOWED_VIEWER,
    DRUM_VIEWER,
    GUITAR_VIEWER,
    KARAOKE_VIEWER,
    PIANO_VIEWER,
    REASON_ALREADY_SHOWN,
    REASON_NEEDS_HITS,
    REASON_NEEDS_PITCHES,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    UKULELE_VIEWER,
    VOICE_VIEWER,
    ViewerChoice,
    find_instrument,
    instrument_family,
    is_main_part,
)
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    HARMONICA_VIEWER,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
)
from zapada.errors import ErrorInfo
from zapada.works.parts import MIX_PART, Part

VIEWER_LABELS = {
    PIANO_VIEWER: lambda: QCoreApplication.translate("Viewers", "Piano"),
    STAFF_VIEWER: lambda: QCoreApplication.translate("Viewers", "Staff"),
    ROLL_VIEWER: lambda: QCoreApplication.translate("Viewers", "Roll"),
    TABLATURE_VIEWER: lambda: QCoreApplication.translate("Viewers", "Tablature"),
    GUITAR_VIEWER: lambda: QCoreApplication.translate("Viewers", "Guitar"),
    BASS_VIEWER: lambda: QCoreApplication.translate("Viewers", "Bass"),
    UKULELE_VIEWER: lambda: QCoreApplication.translate("Viewers", "Ukulele"),
    BOWED_VIEWER: lambda: QCoreApplication.translate("Viewers", "Bowed strings"),
    WOODWIND_VIEWER: lambda: QCoreApplication.translate("Viewers", "Keys"),
    VALVES_VIEWER: lambda: QCoreApplication.translate("Viewers", "Valves"),
    SLIDE_VIEWER: lambda: QCoreApplication.translate("Viewers", "Slide"),
    HARMONICA_VIEWER: lambda: QCoreApplication.translate("Viewers", "Harmonica"),
    BANDONEON_VIEWER: lambda: QCoreApplication.translate("Viewers", "Bandoneon"),
    BUTTON_ACCORDION_VIEWER: lambda: QCoreApplication.translate("Viewers", "Button accordion"),
    DRUM_VIEWER: lambda: QCoreApplication.translate("Viewers", "Drums"),
    VOICE_VIEWER: lambda: QCoreApplication.translate("Viewers", "Voice"),
    KARAOKE_VIEWER: lambda: QCoreApplication.translate("Viewers", "Karaoke"),
}
VIEWER_INSTRUMENTS = {PIANO_VIEWER: ("piano", "keyboard"), STAFF_VIEWER: ("staff", "generic"),
                      ROLL_VIEWER: ("roll", "generic"), TABLATURE_VIEWER: ("tablature", "generic"),
                      GUITAR_VIEWER: (GUITAR_VIEWER, "fretted"), BASS_VIEWER: (BASS_VIEWER, "fretted"),
                      UKULELE_VIEWER: (UKULELE_VIEWER, "fretted"), BOWED_VIEWER: (BOWED_VIEWER, "bowed"),
                      WOODWIND_VIEWER: ("alto-sax", "woodwind"), VALVES_VIEWER: ("trumpet-bb", "brass"),
                      SLIDE_VIEWER: ("trombone-tenor", "brass"), HARMONICA_VIEWER: ("diatonic-harmonica", "harmonica"),
                      BANDONEON_VIEWER: ("bandoneon", "keyboard"),
                      BUTTON_ACCORDION_VIEWER: ("button-accordion", "keyboard"), DRUM_VIEWER: ("drum-kit", "percussion"),
                      VOICE_VIEWER: ("voice", "voice")}
# Visores sin ficha de instrumento: su ícono es uno de la interfaz.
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
        REASON_NEEDS_PITCHES: lambda: QCoreApplication.translate("Viewers", "this part has no pitches to read here"),
        REASON_NEEDS_HITS: lambda: QCoreApplication.translate("Viewers", "this part has no drum hits to read here"),
        REASON_ALREADY_SHOWN: lambda: QCoreApplication.translate("Viewers", "already on the stage"),
    }
    return texts[reason]()


def part_label(track: str) -> str:
    """El nombre de una parte: la de una obra sin separar es "Full mix"; las demás, el nombre de su pista."""
    if track == MIX_PART:
        return QCoreApplication.translate("Viewers", "Full mix")
    return track_label(track)


def part_name(part: Part) -> str:
    """El nombre de una parte en el idioma vigente: el de su unidad curada (el mismo que el panel Pistas) o el de su
    pista. Una línea de una sección lleva el de la sección y su número ("Coros 1")."""
    if part.line:
        section = unit_name(part.section_unit) if part.section_unit is not None else part_label(part.section)
        return f"{section} {part.line}"
    return unit_name(part.unit) if part.unit is not None else part_label(part.track)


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
    return instrument_icon(part.instrument, instrument_family(part.instrument), part_color(part))


@dataclass(frozen=True)
class PartRowState:
    """Lo que muestra una fila del menú Parte: la parte, si es la que se ve y si ya hay un trabajo que la transcribe."""

    part: Part
    is_current: bool
    is_transcribing: bool


def part_status_text(state: PartRowState) -> str:
    part = state.part
    if state.is_transcribing:
        return QCoreApplication.translate("Viewers", "Transcribing...")
    if part.has_notes:
        return QCoreApplication.translate("Viewers", "Has notes")
    if part.reason:
        return error_text(ErrorInfo(part.reason, {"track": part_name(part)}))
    return QCoreApplication.translate("Viewers", "No notes yet")


STAGE_PART_LABELS = {
    "video": lambda: QCoreApplication.translate("Viewers", "Video"),
    "keyboard": lambda: QCoreApplication.translate("Viewers", "Keyboard"),
    "roll": lambda: QCoreApplication.translate("Viewers", "Notes"),
}


@dataclass(frozen=True)
class StagePartChoice:
    """Una parte del escenario que se puede cerrar con su X (el video, o el teclado o las notas del visor de piano) y
    si se ve ahora."""

    part: str
    is_shown: bool


class ViewerMenu(QMenu):
    """Menú Visor de un lugar del escenario: los visores y, debajo, las partes del escenario que se muestran u ocultan."""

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
                # Fusion dibuja las secciones de QMenu sin su texto: el título va como una opción apagada.
                self.addSeparator()
                self.addAction(QCoreApplication.translate("Viewers", "Read in another instrument")).setEnabled(False)
            text = viewer_label(choice.viewer)
            if choice.is_native:
                text = QCoreApplication.translate("Viewers", "{viewer} (its own viewer)").format(viewer=text)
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
            self.addAction(QCoreApplication.translate("Viewers", "Parts on the stage")).setEnabled(False)
        for choice in parts:
            keys = display_keys(SHORTCUTS_BY_ID[f"toggle_{choice.part}"])
            action = self.addAction(icon(SHORTCUTS_BY_ID[f"toggle_{choice.part}"].icon, theme.TEXT),
                                    f"{STAGE_PART_LABELS[choice.part]()}\t{keys}")
            action.setCheckable(True)
            action.setChecked(choice.is_shown)
            action.setData(f"part:{choice.part}")
            action.triggered.connect(lambda _checked=False, part=choice.part: self.part_toggled.emit(part))

    def action_for(self, viewer: str):
        return next((action for action in self.actions() if action.data() == viewer), None)

    def part_action_for(self, part: str):
        return self.action_for(f"part:{part}")


class PartRow(QFrame):
    """Una parte en el menú Parte: clic para verla; "Transcribe" encola su transcripción."""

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
        bind_text(self.name_label, lambda: part_name(part))
        self.name_label.setObjectName("PartName")
        self.instrument_label = QLabel()
        bind_text(self.instrument_label, lambda: instrument_name(part.instrument))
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
        self.transcribe_button = small_button(lambda: QCoreApplication.translate("Viewers", "Transcribe"),
                                              "ph.music-notes")
        bind_tooltip(self.transcribe_button, lambda: QCoreApplication.translate(
            "Viewers", "Transcribe this part (it runs in the Jobs panel)"))
        self.transcribe_button.setVisible(not part.has_notes and part.can_transcribe and not state.is_transcribing)
        self.transcribe_button.clicked.connect(lambda: self.transcribe_requested.emit(self.track))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_1, theme.SPACE_2, theme.SPACE_1)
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
    """Menú Parte de un lugar del escenario: un panel flotante como el de Yo toco (filas con botón propio, que un
    QMenu no deja abiertas), con el título y una fila por parte."""

    part_chosen = Signal(str)
    transcribe_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumWidth(PART_MENU_WIDTH)
        self.rows: dict[str, PartRow] = {}
        self.title = QLabel()
        self.title.setObjectName("SectionTitle")
        bind_text(self.title, lambda: QCoreApplication.translate("Viewers", "Part"))
        self.rows_layout = QVBoxLayout()
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.title)
        layout.addLayout(self.rows_layout)

    def set_rows(self, states: list[PartRowState]) -> None:
        for row in self.rows.values():
            self.rows_layout.removeWidget(row)
            row.deleteLater()
        self.rows = {}
        for state in states:
            row = PartRow(state, self)
            row.chosen.connect(self._on_chosen)
            row.transcribe_requested.connect(self._on_transcribe)
            self.rows_layout.addWidget(row)
            self.rows[state.part.track] = row
        self.adjustSize()

    def popup(self, position: QPoint) -> None:
        """Se abre con la esquina de arriba a la izquierda en `position` (global), dentro de la pantalla."""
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
