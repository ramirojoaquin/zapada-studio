"""La vista "Notes" del visor de partitura: el acorde que suena anotado (el símbolo enorme a la izquierda, el
pentagrama fijo con el nombre y la función de cada nota al medio y 4 datos a la derecha) y la tonalidad (elegida, o
la sugerida por la obra), cuyos controles van en la barra del visor. Sin compases, cursor ni ritmo: no graba la
partitura entera."""
from __future__ import annotations

import logging
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QWidget

from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call
from zapada.app.viewers.piano.keyboard import HAND_UNKNOWN, HandNoteIndex
from zapada.app.viewers.score.chord_panel import (
    FACT_VALUE_SIZE,
    FACT_VALUE_SIZE_NARROW,
    SYMBOL_SIZE,
    SYMBOL_SIZE_NARROW,
    SYMBOL_SIZE_TALL,
    ChordFacts,
    ChordPoster,
)
from zapada.app.viewers.score.key_names import key_display_name, transpose_key
from zapada.app.viewers.score.key_picker import KeySelect
from zapada.app.viewers.score.static_staff import StaffChord, StaticStaff
from zapada.app.viewers.sounding_notes import (
    DEFAULT_MINIMUM_FIGURE_SECONDS,
    find_held_notes,
    find_pedal_start,
    find_sounding_notes,
    sort_pedal_spans,
)
from zapada.app.work.wait_session import MidiService
from zapada.score.harmony import Key
from zapada.works.multitrack import estimate_notes_key

logger = logging.getLogger(__name__)

LIVE_INPUT_OWNER = "staff"  # nombre con el que el pentagrama pide la entrada MIDI al servicio
# Por debajo de este ancho del panel todo se compacta (símbolo, datos y separaciones más chicos).
NARROW_WIDTH = 1400
# Desde este alto del panel (500) el símbolo crece; la vista no incluye la barra del visor (56 px).
TALL_HEIGHT = 500 - 56
# Anchos del cartel y de los datos y separación entre las 3 zonas: normal, alto y angosto.
HERO_WIDTH, HERO_WIDTH_TALL, HERO_WIDTH_NARROW = 460, 560, 300
FACTS_WIDTH, FACTS_WIDTH_NARROW = 280, 220
ZONE_GAP, ZONE_GAP_NARROW = 40, 24
# Márgenes de la vista: los costados y abajo (arriba los pone la barra del visor) y el de los separadores.
VIEW_MARGIN = 16
DIVIDER_MARGIN = 16
CONTROLS_SPACING = 12
USE_BUTTON_HEIGHT = 32


def estimate_suggested_key(index: HandNoteIndex | None) -> Key | None:
    """La tonalidad de toda la obra, con cada nota pesando lo que dura; None si no hay notas o no se decide."""
    return None if index is None else estimate_notes_key(index.starts, index.ends, index.pitches)


def build_divider() -> QFrame:
    divider = QFrame()
    divider.setFixedWidth(1)
    divider.setStyleSheet(f"background: {theme.BORDER.name()}; margin: {DIVIDER_MARGIN}px 0;")
    return divider


class NotesView(QWidget):
    """El acorde anotado. `header_controls` (usar la sugerida y el selector de tonalidad) lo pone el visor en su barra."""

    key_changed = Signal(object)  # Key | None, solo cuando la persona la elige (selector o "Usar")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NotesView")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._index: HandNoteIndex | None = None
        self._is_transcribed = False
        self._pedal_spans: tuple[tuple[float, float], ...] = ()
        self._minimum_seconds = DEFAULT_MINIMUM_FIGURE_SECONDS
        self._key: Key | None = None
        self._suggested: Key | None = None
        self._transpose = 0
        self._seconds = 0.0
        self._midi: MidiService | None = None
        self._is_live_allowed = True
        self._is_listening = False
        self._live_pitches: set[int] = set()
        self._is_live_pedal_down = False
        self._build_interface()
        bind_call(self, self._refresh_texts)

    def _build_interface(self) -> None:
        self.use_button = QPushButton()
        self.use_button.setObjectName("UseSuggestedKey")
        self.use_button.setProperty("variant", "ghost")
        self.use_button.setFixedHeight(USE_BUTTON_HEIGHT)
        self.use_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.use_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.use_button.clicked.connect(self._apply_suggestion)
        self.key_select = KeySelect()
        self.key_select.key_chosen.connect(self.choose_key)
        self.header_controls = QWidget()
        controls_layout = QHBoxLayout(self.header_controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(CONTROLS_SPACING)
        controls_layout.addWidget(self.use_button)
        controls_layout.addWidget(self.key_select)
        self.poster = ChordPoster()
        self.staff = StaticStaff()
        self.facts = ChordFacts()
        self._body = QHBoxLayout(self)
        self._body.setContentsMargins(VIEW_MARGIN, 0, VIEW_MARGIN, VIEW_MARGIN)
        self._body.addWidget(self.poster)
        self._body.addWidget(build_divider())
        self._body.addWidget(self.staff, 1)
        self._body.addWidget(build_divider())
        self._body.addWidget(self.facts)
        self._arrange()
        self._refresh_texts()
        self._refresh_notes()

    def _refresh_texts(self) -> None:
        self.use_button.setToolTip(self.tr("The key estimated from the whole work"))
        self._refresh_suggestion()

    def _refresh_suggestion(self) -> None:
        is_offered = self._suggested is not None and self._suggested != self._key
        if self._suggested is not None:
            self.use_button.setText(self.tr("Use {key}").format(key=key_display_name(self._suggested)))
        self.use_button.setVisible(is_offered)
        self.key_select.set_keys(self._key, self._suggested)

    @property
    def key(self) -> Key | None:
        return self._key

    @property
    def suggested_key(self) -> Key | None:
        return self._suggested

    def set_source(self, index: HandNoteIndex | None, is_transcribed: bool, pedal: Sequence[dict] | None = None) -> None:
        """Las notas de la obra y los tramos del pedal derecho. La tonalidad sugerida se calcula una vez por cada carga
        (no en cada cuadro)."""
        self._is_transcribed = is_transcribed
        self._pedal_spans = sort_pedal_spans(pedal)
        if index is not self._index:
            self._index = index
            self._suggested = estimate_suggested_key(index)
            self._refresh_suggestion()
        self._refresh_notes()

    def set_minimum_figure(self, seconds: float) -> None:
        """Cuánto dura como mínimo una nota en el pentagrama: la semicorchea al tempo de la obra."""
        if seconds != self._minimum_seconds:
            self._minimum_seconds = seconds
            self._refresh_notes()

    def set_key(self, key: Key | None) -> None:
        """La tonalidad guardada de la obra; no avisa (solo la elección de la persona avisa)."""
        if key == self._key:
            return
        self._key = key
        self._refresh_suggestion()
        self._refresh_notes()

    def set_transpose(self, semitones: int) -> None:
        if semitones != self._transpose:
            self._transpose = semitones
            self._refresh_notes()

    def update_time(self, seconds: float) -> None:
        self._seconds = seconds
        self._refresh_notes()

    def choose_key(self, key: Key | None) -> None:
        self.set_key(key)
        self.key_changed.emit(key)

    def _apply_suggestion(self) -> None:
        if self._suggested is not None:
            self.choose_key(self._suggested)

    def _find_chord(self) -> StaffChord:
        """Lo que suena ahora (la obra transportada y el teclado en vivo) y lo que sostiene el pedal."""
        sounding: dict[int, int] = {}
        held: dict[int, int] = {}
        is_pedal_down = False
        if self._index is not None:
            for pitch, hand in find_sounding_notes(self._index, self._seconds, self._is_transcribed,
                                                   self._minimum_seconds):
                sounding[pitch + self._transpose] = hand
            for pitch, hand in find_held_notes(self._index, self._pedal_spans, self._seconds, self._is_transcribed,
                                               self._minimum_seconds):
                held[pitch + self._transpose] = hand
            is_pedal_down = find_pedal_start(self._pedal_spans, self._seconds) is not None
        for pitch in self._live_pitches:
            sounding.setdefault(pitch, HAND_UNKNOWN)
            held.pop(pitch, None)
        is_pedal_down = is_pedal_down or self._is_live_pedal_down
        return StaffChord(tuple(sorted(sounding.items())), tuple(sorted(held.items())),
                          transpose_key(self._key, self._transpose), is_pedal_down)

    def _refresh_notes(self) -> None:
        chord = self._find_chord()
        if not self.staff.set_chord(chord):
            return
        reading = self.staff.reading
        self.poster.show_reading(reading)
        self.facts.show_reading(reading, len(chord.sounding), len(chord.held))

    def attach_midi(self, midi: MidiService) -> None:
        self._midi = midi
        midi.note_received.connect(self._on_live_note)
        midi.pedal_changed.connect(self._on_live_pedal)

    def set_live_allowed(self, is_allowed: bool) -> None:
        """Falso mientras el modo de espera usa el teclado: ahí el pentagrama no escucha."""
        self._is_live_allowed = is_allowed
        self._update_listening()

    @property
    def is_listening(self) -> bool:
        return self._is_listening

    def _update_listening(self) -> None:
        should_listen = self._midi is not None and self._is_live_allowed and self.isVisible()
        if should_listen == self._is_listening:
            return
        self._is_listening = should_listen
        if should_listen:
            self._midi.acquire_input(LIVE_INPUT_OWNER)
        else:
            self._midi.release_input(LIVE_INPUT_OWNER)
            if self._live_pitches or self._is_live_pedal_down:
                self._live_pitches.clear()
                self._is_live_pedal_down = False
                self._refresh_notes()

    def _on_live_pedal(self, event) -> None:
        if not self._is_listening or event.is_down == self._is_live_pedal_down:
            return
        self._is_live_pedal_down = event.is_down
        self._refresh_notes()

    def _on_live_note(self, event) -> None:
        if not self._is_listening:
            return
        if event.is_on:
            self._live_pitches.add(event.pitch)
        else:
            self._live_pitches.discard(event.pitch)
        self._refresh_notes()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._update_listening()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._update_listening()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """Anchos de las 3 zonas, separación y tamaños de letra según el tamaño del panel."""
        is_narrow = self.width() < NARROW_WIDTH
        is_tall = self.height() >= TALL_HEIGHT
        hero_width = HERO_WIDTH_NARROW if is_narrow else (HERO_WIDTH_TALL if is_tall else HERO_WIDTH)
        self.poster.setFixedWidth(hero_width)
        self.poster.set_symbol_size(SYMBOL_SIZE_NARROW if is_narrow else (SYMBOL_SIZE_TALL if is_tall else SYMBOL_SIZE))
        self.facts.setFixedWidth(FACTS_WIDTH_NARROW if is_narrow else FACTS_WIDTH)
        self.facts.set_value_size(FACT_VALUE_SIZE_NARROW if is_narrow else FACT_VALUE_SIZE)
        self._body.setSpacing(ZONE_GAP_NARROW if is_narrow else ZONE_GAP)
