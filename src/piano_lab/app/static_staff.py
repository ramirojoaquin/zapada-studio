"""Pentagrama doble fijo (clave de sol y de fa con llave) que enciende las notas que suenan ahora, sin compás ni cursor.

Las notas se escriben con la ortografía de `read_chord` (con la tonalidad elegida) y se dibujan con Verovio en el
mismo proceso (`staff_mei`); el SVG resultante se pinta con QSvgRenderer, escalado para entrar en el widget.
"""
from __future__ import annotations

import logging
import time

from PySide6.QtCore import QByteArray, QRectF
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QSizePolicy, QWidget

from piano_lab.app import theme
from piano_lab.app.keyboard import HAND_LEFT, HAND_RIGHT
from piano_lab.app.score_engraving import EngravingError
from piano_lab.app.staff_mei import StaffDrawing, StaffNote, render_staff, spell_sounding_notes
from piano_lab.harmony import Key

logger = logging.getLogger(__name__)

MIN_STAFF_HEIGHT = 220
MAX_STAFF_SCALE = 4.0  # tope de ampliación sobre el tamaño del SVG: llena el alto disponible sin volverse gigante en una ventana enorme


def pick_hand_color(hand: int) -> str:
    """Color de la mano; sin mano conocida, la tinta neutra."""
    if hand == HAND_RIGHT:
        return theme.RIGHT_HAND.name()
    if hand == HAND_LEFT:
        return theme.LEFT_HAND.name()
    return theme.TEXT.name()


class StaticStaff(QWidget):
    """Dibuja el conjunto de notas que se le da; solo vuelve a dibujar cuando el conjunto o la tonalidad cambian."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(MIN_STAFF_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._notes: tuple[tuple[int, int], ...] = ()
        self._key: Key | None = None
        self._drawing: StaffDrawing | None = None
        self._renderer: QSvgRenderer | None = None
        self.last_render_seconds = 0.0
        self.set_notes((), None)

    @property
    def notes(self) -> tuple[tuple[int, int], ...]:
        return self._notes

    @property
    def key(self) -> Key | None:
        return self._key

    def set_notes(self, notes: tuple[tuple[int, int], ...], key: Key | None) -> bool:
        """Pares (altura, mano) que suenan, sin repetir alturas. Devuelve si hubo que redibujar."""
        if self._drawing is not None and notes == self._notes and key == self._key:
            return False
        self._notes = notes
        self._key = key
        spelled = spell_sounding_notes(notes, key)
        staff_notes = [StaffNote(spelled[pitch], hand, pick_hand_color(hand)) for pitch, hand in notes if pitch in spelled]
        started = time.perf_counter()
        try:
            self._drawing = render_staff(staff_notes, key, theme.TEXT.name())
        except EngravingError as error:
            logger.error("No se pudo dibujar el pentagrama fijo: %s", error)
            self._drawing = None
            self._renderer = None
            self.update()
            return True
        self.last_render_seconds = time.perf_counter() - started
        self._renderer = QSvgRenderer(QByteArray(self._drawing.svg))
        self.update()
        return True

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), theme.SURFACE)
        if self._renderer is None or self._drawing is None:
            return
        width, height = self._drawing.width, self._drawing.height
        scale = min(self.width() / width, self.height() / height, MAX_STAFF_SCALE)
        target = QRectF(0.0, 0.0, width * scale, height * scale)
        target.moveCenter(QRectF(self.rect()).center())
        self._renderer.render(painter, target)
