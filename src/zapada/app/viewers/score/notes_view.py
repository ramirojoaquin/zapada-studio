"""The "Notes" view of the score viewer: the sounding chord annotated (the huge symbol on the left, the fixed staff
with the name and function of each note in the middle and 4 facts on the right) and the key (chosen, or the one the
work suggests), whose controls go in the viewer bar. No measures, cursor or rhythm: it does not engrave the whole
score."""
from __future__ import annotations

import logging
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QWidget

from zapada.app.player.input_services import MidiService
from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call
from zapada.app.viewers.note_index import HAND_UNKNOWN, HandNoteIndex
from zapada.app.viewers.score.chord_controls import ChordControls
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
from zapada.chords.document import ChordsDocument, document_key, find_chord_at
from zapada.score.harmony import Key, chord_label
from zapada.works.multitrack import estimate_notes_key
from zapada.works.view_state import DEFAULT_CHORD_SOURCE, DEFAULT_CHORD_STYLE

logger = logging.getLogger(__name__)

LIVE_INPUT_OWNER = "staff"  # name the staff asks the service for the MIDI input with
# Below this panel width everything compacts (smaller symbol, facts and gaps).
NARROW_WIDTH = 1400
# From this panel height (500) the symbol grows; the view does not include the viewer bar (56 px).
TALL_HEIGHT = 500 - 56
# Widths of the sign and of the facts and the gap between the 3 zones: normal, tall and narrow.
HERO_WIDTH, HERO_WIDTH_TALL, HERO_WIDTH_NARROW = 460, 560, 300
FACTS_WIDTH, FACTS_WIDTH_NARROW = 280, 220
ZONE_GAP, ZONE_GAP_NARROW = 40, 24
# Margins of the view: the sides and the bottom (the viewer bar sets the top) and that of the separators.
VIEW_MARGIN = 16
DIVIDER_MARGIN = 16
CONTROLS_SPACING = 12
USE_BUTTON_HEIGHT = 32


def estimate_suggested_key(index: HandNoteIndex | None) -> Key | None:
    """The key of the whole work, with each note weighing as long as it lasts; None if there are no notes or it is
    undecided."""
    return None if index is None else estimate_notes_key(index.starts, index.ends, index.pitches)


def build_divider() -> QFrame:
    divider = QFrame()
    divider.setFixedWidth(1)
    theme.bind_style_sheet(divider, lambda: f"background: {theme.BORDER.name()}; margin: {DIVIDER_MARGIN}px 0;")
    return divider


class NotesView(QWidget):
    """The annotated chord. `header_controls` (use the suggested one and the key picker) is placed by the viewer in
    its bar."""

    key_changed = Signal(object)  # Key | None, only when the person chooses it (picker or "Use")
    analyze_chords_requested = Signal()
    chord_options_changed = Signal(str, str, bool)  # source, style and simplified, only when the person chooses them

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
        self._chords: ChordsDocument | None = None
        self._chord_source = DEFAULT_CHORD_SOURCE
        self._chord_style = DEFAULT_CHORD_STYLE
        self._is_chord_simplified = False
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
        self.chord_controls = ChordControls()
        self.chord_controls.changed.connect(self._on_chord_options_chosen)
        self.chord_controls.analyze_requested.connect(self.analyze_chords_requested)
        self.chord_controls.set_has_chords(False)
        controls_layout.addWidget(self.chord_controls)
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

    def set_source(self, index: HandNoteIndex | None, is_transcribed: bool,
                   pedal: Sequence[dict] | None = None) -> None:
        """The notes of the work and the sustain pedal spans. The suggested key is computed once per load (not on
        every frame)."""
        self._is_transcribed = is_transcribed
        self._pedal_spans = sort_pedal_spans(pedal)
        if index is not self._index:
            self._index = index
            self._suggested = estimate_suggested_key(index)
            self._refresh_suggestion()
        self._refresh_notes()

    def set_minimum_figure(self, seconds: float) -> None:
        """The minimum length of a note on the staff: the sixteenth at the tempo of the work."""
        if seconds != self._minimum_seconds:
            self._minimum_seconds = seconds
            self._refresh_notes()

    def set_key(self, key: Key | None) -> None:
        """The saved key of the work; it does not notify (only the person's choice notifies)."""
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
        """What sounds now (the transposed work and the live keyboard) and what the pedal holds."""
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

    def set_chords(self, document: ChordsDocument | None) -> None:
        """The chords read from the audio (analysis/chords.json); None if the work has none."""
        self._chords = document
        self.chord_controls.set_has_chords(document is not None)
        self._refresh_notes()

    def set_chord_options(self, source: str, style: str, is_simplified: bool) -> None:
        """The saved options of the work; they do not notify (only the person's choice notifies)."""
        self._chord_source, self._chord_style, self._is_chord_simplified = source, style, is_simplified
        self.chord_controls.show_options(source, style, is_simplified)
        self._refresh_notes()

    @property
    def is_audio_chords_shown(self) -> bool:
        return self._chord_source == "audio" and self._chords is not None

    def _on_chord_options_chosen(self, source: str, style: str, is_simplified: bool) -> None:
        self.set_chord_options(source, style, is_simplified)
        self.chord_options_changed.emit(source, style, is_simplified)

    def _chord_key(self) -> Key | None:
        """The key for the degrees: the chosen one; otherwise, that of the audio or the one the notes suggest."""
        if self._key is not None:
            return transpose_key(self._key, self._transpose)
        return document_key(self._chords) if self._chords is not None else self._suggested

    def _refresh_notes(self) -> None:
        if self.is_audio_chords_shown:
            segment = find_chord_at(self._chords.chords, self._seconds)
            self.poster.show_label("" if segment is None else chord_label(
                segment.symbol, self._chord_key(), self._chord_style, self._is_chord_simplified))
            self.facts.show_reading(None, 0, 0)
            return
        chord = self._find_chord()
        if not self.staff.set_chord(chord):
            return
        reading = self.staff.reading
        label = "" if reading is None else chord_label(reading.symbol, self._chord_key(), self._chord_style,
                                                        self._is_chord_simplified)
        self.poster.show_reading(reading, label)
        self.facts.show_reading(reading, len(chord.sounding), len(chord.held))

    def attach_midi(self, midi: MidiService) -> None:
        self._midi = midi
        midi.note_received.connect(self._on_live_note)
        midi.pedal_changed.connect(self._on_live_pedal)

    def set_live_allowed(self, is_allowed: bool) -> None:
        """False while the wait mode uses the keyboard: then the staff does not listen."""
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
        """Widths of the 3 zones, gap and font sizes from the panel size."""
        is_narrow = self.width() < NARROW_WIDTH
        is_tall = self.height() >= TALL_HEIGHT
        hero_width = HERO_WIDTH_NARROW if is_narrow else (HERO_WIDTH_TALL if is_tall else HERO_WIDTH)
        self.poster.setFixedWidth(hero_width)
        self.poster.set_symbol_size(SYMBOL_SIZE_NARROW if is_narrow else (SYMBOL_SIZE_TALL if is_tall else SYMBOL_SIZE))
        self.facts.setFixedWidth(FACTS_WIDTH_NARROW if is_narrow else FACTS_WIDTH)
        self.facts.set_value_size(FACT_VALUE_SIZE_NARROW if is_narrow else FACT_VALUE_SIZE)
        self._body.setSpacing(ZONE_GAP_NARROW if is_narrow else ZONE_GAP)
