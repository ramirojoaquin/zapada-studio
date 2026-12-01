"""La vista "Notes" del visor de partitura: el pentagrama fijo con las notas que suenan, el panel del acorde y la
tonalidad (elegida, o la sugerida por la obra). Sin compases, cursor ni ritmo: no graba la partitura entera."""
from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QBoxLayout, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from piano_lab.app import theme
from piano_lab.app.chord_panel import ChordPanel
from piano_lab.app.key_names import key_display_name, transpose_key
from piano_lab.app.keyboard import HAND_UNKNOWN, HandNoteIndex
from piano_lab.app.live_text import bind_call
from piano_lab.app.sounding_notes import find_sounding_notes
from piano_lab.app.static_staff import StaticStaff
from piano_lab.app.wait_session import MidiService
from piano_lab.harmony import ALL_KEYS, Key, estimate_key, read_chord

logger = logging.getLogger(__name__)

LIVE_INPUT_OWNER = "staff"  # nombre con el que el pentagrama pide la entrada MIDI al servicio
SIDE_PANEL_WIDTH = 280
NARROW_WIDTH = 640  # por debajo de este ancho el panel del acorde pasa debajo del pentagrama
QWIDGETSIZE_MAX = 16777215  # el máximo de Qt: sin límite de tamaño
NO_KEY_INDEX = 0  # la primera opción del selector es "sin tonalidad"


def estimate_suggested_key(index: HandNoteIndex | None) -> Key | None:
    """La tonalidad de toda la obra, con cada nota pesando lo que dura; None si no hay notas o no se decide."""
    if index is None or len(index) == 0:
        return None
    weights = np.bincount(np.asarray(index.pitches, dtype=int) % 12, weights=np.asarray(index.ends) - np.asarray(index.starts),
                          minlength=12)
    estimate = estimate_key(range(12), weights.tolist())
    return None if estimate is None else estimate.key


class NotesView(QWidget):
    """Pentagrama fijo, panel del acorde y barra de tonalidad."""

    key_changed = Signal(object)  # Key | None, solo cuando la persona la elige (selector o "Apply")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._index: HandNoteIndex | None = None
        self._is_transcribed = False
        self._key: Key | None = None
        self._suggested: Key | None = None
        self._transpose = 0
        self._seconds = 0.0
        self._midi: MidiService | None = None
        self._is_live_allowed = True
        self._is_listening = False
        self._live_pitches: set[int] = set()
        self._build_interface()
        bind_call(self, self._refresh_texts)

    def _build_interface(self) -> None:
        self.suggestion_label = QLabel()
        self.suggestion_label.setObjectName("Muted")
        self.apply_button = QPushButton()
        self.apply_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.apply_button.clicked.connect(self._apply_suggestion)
        self.key_caption = QLabel()
        self.key_caption.setObjectName("Caption")
        self.key_combo = QComboBox()
        self.key_combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.key_combo.addItem("")
        for key in ALL_KEYS:
            self.key_combo.addItem("", key)
        self.key_combo.activated.connect(self._on_combo_activated)
        key_bar = QWidget()
        bar_layout = QHBoxLayout(key_bar)
        bar_layout.setContentsMargins(theme.SPACE_3, theme.SPACE_2, theme.SPACE_3, theme.SPACE_2)
        bar_layout.setSpacing(theme.SPACE_2)
        bar_layout.addWidget(self.suggestion_label)
        bar_layout.addWidget(self.apply_button)
        bar_layout.addStretch(1)
        bar_layout.addWidget(self.key_caption)
        bar_layout.addWidget(self.key_combo)
        self.staff = StaticStaff()
        self.chord_panel = ChordPanel()
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.NoFrame)
        divider.setStyleSheet(f"background: {theme.BORDER.name()};")
        self._divider = divider
        self._body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(0)
        self._body.addWidget(self.staff, 1)
        self._body.addWidget(divider)
        self._body.addWidget(self.chord_panel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(key_bar)
        layout.addLayout(self._body, 1)
        self._arrange(False)
        self._refresh_texts()
        self._refresh_notes()

    def _refresh_texts(self) -> None:
        self.key_caption.setText(self.tr("Key"))
        self.apply_button.setText(self.tr("Apply"))
        self.apply_button.setToolTip(self.tr("Use the suggested key for the staff and the chord names"))
        self.key_combo.setToolTip(self.tr("Key used to write the notes on the staff"))
        self.key_combo.setItemText(NO_KEY_INDEX, self.tr("No key"))
        for position, key in enumerate(ALL_KEYS, start=1):
            self.key_combo.setItemText(position, key_display_name(key))
        self._refresh_suggestion()

    def _refresh_suggestion(self) -> None:
        if self._suggested is None:
            self.suggestion_label.setText(self.tr("No key suggestion"))
        else:
            self.suggestion_label.setText(self.tr("Suggested key: {key}").format(key=key_display_name(self._suggested)))
        self.apply_button.setEnabled(self._suggested is not None and self._suggested != self._key)
        position = NO_KEY_INDEX if self._key is None else ALL_KEYS.index(self._key) + 1
        self.key_combo.setCurrentIndex(position)

    @property
    def key(self) -> Key | None:
        return self._key

    @property
    def suggested_key(self) -> Key | None:
        return self._suggested

    def set_source(self, index: HandNoteIndex | None, is_transcribed: bool) -> None:
        """Las notas de la obra. La tonalidad sugerida se calcula una vez por cada carga (no en cada cuadro)."""
        self._is_transcribed = is_transcribed
        if index is not self._index:
            self._index = index
            self._suggested = estimate_suggested_key(index)
            self._refresh_suggestion()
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

    def _on_combo_activated(self, position: int) -> None:
        self.choose_key(None if position == NO_KEY_INDEX else ALL_KEYS[position - 1])

    def _find_notes(self) -> tuple[tuple[int, int], ...]:
        sounding = () if self._index is None else find_sounding_notes(self._index, self._seconds, self._is_transcribed)
        shifted = {pitch + self._transpose: hand for pitch, hand in sounding}
        for pitch in self._live_pitches:
            shifted.setdefault(pitch, HAND_UNKNOWN)
        return tuple(sorted(shifted.items()))

    def _refresh_notes(self) -> None:
        notes = self._find_notes()
        shown_key = transpose_key(self._key, self._transpose)
        if not self.staff.set_notes(notes, shown_key):
            return
        reading = read_chord([pitch for pitch, _hand in notes], shown_key)
        self.chord_panel.show_reading(reading, len(notes))

    def attach_midi(self, midi: MidiService) -> None:
        self._midi = midi
        midi.note_received.connect(self._on_live_note)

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
            if self._live_pitches:
                self._live_pitches.clear()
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
        self._arrange(self.width() < NARROW_WIDTH)

    def _arrange(self, is_narrow: bool) -> None:
        """Ancho suficiente: el panel a la derecha; angosto: debajo del pentagrama."""
        self._body.setDirection(QBoxLayout.Direction.TopToBottom if is_narrow else QBoxLayout.Direction.LeftToRight)
        self.chord_panel.setMinimumWidth(0 if is_narrow else SIDE_PANEL_WIDTH)
        self.chord_panel.setMaximumWidth(QWIDGETSIZE_MAX if is_narrow else SIDE_PANEL_WIDTH)
        self._divider.setMinimumSize(0 if is_narrow else 1, 1 if is_narrow else 0)
        self._divider.setMaximumSize(QWIDGETSIZE_MAX if is_narrow else 1, 1 if is_narrow else QWIDGETSIZE_MAX)
