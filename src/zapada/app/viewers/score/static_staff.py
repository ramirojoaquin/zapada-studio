"""Pentagrama doble fijo (clave de sol y de fa con llave) con las notas que suenan ahora, sin compás ni cursor, y cada
nota anotada al costado con su nombre y su función en el acorde.

Las notas se escriben con la ortografía de `read_chord` (con la tonalidad elegida) y se dibujan con Verovio en el
mismo proceso (`staff_mei`); el SVG se pinta con QSvgRenderer y las anotaciones (líneas guía, nombre y función) con
QPainter, a partir de la posición de cada cabeza que Verovio deja en el SVG. Las notas que solo sostiene el pedal van
en el color de su mano apagado y, con el pedal pisado, aparece "Ped." debajo.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.ui import theme
from zapada.app.ui.layout_direction import keep_left_to_right
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.app.viewers.score.score_engraving import EngravingError
from zapada.app.viewers.score.staff_mei import StaffDrawing, StaffNote, render_staff
from zapada.score.harmony import ChordReading, Key, read_chord

logger = logging.getLogger(__name__)

MIN_STAFF_HEIGHT = 160
# Ancho reservado a la derecha del pentagrama para las anotaciones (nombre y función de cada nota).
LABEL_COLUMN_WIDTH = 136
# Distancia del final de las líneas a la columna de anotaciones.
LABEL_OFFSET = 32
# Ancho fijo del nombre de la nota, para que las funciones queden alineadas.
NOTE_NAME_WIDTH = 36
# Separación entre el nombre y la función, y mínima vertical entre dos anotaciones.
LABEL_SPACING = 8
MIN_LABEL_GAP = 24
# Margen inferior que la última anotación no pasa.
LABEL_BOTTOM_MARGIN = 12
# La línea guía sale del borde derecho del acorde, corre horizontal y dobla hacia la anotación a esta fracción.
GUIDE_START_GAP = 6
GUIDE_END_GAP = 8
GUIDE_BEND = 0.55
GUIDE_OPACITY = 0.6
# Etiqueta de la función: alto de línea, relleno horizontal y radio del borde.
ROLE_LINE_HEIGHT = 16
ROLE_PADDING = 5
ROLE_RADIUS = 4
# Colores de una nota que solo sostiene el pedal, por mano: la cabeza y el nombre (los tonos están en `theme`).
HELD_NOTE_COLORS = {HAND_RIGHT: theme.RIGHT_HAND_HELD, HAND_LEFT: theme.LEFT_HAND_HELD}
HELD_TEXT_COLORS = {HAND_RIGHT: theme.RIGHT_HAND_HELD_TEXT, HAND_LEFT: theme.LEFT_HAND_HELD_TEXT}
# Distancia buscada, en píxeles, entre la armadura y el acorde; las líneas terminan poco después del acorde.
CHORD_GAP = 120
# Los primeros espacios casi no corren el acorde (Verovio ya deja ese aire): desde este, cada uno suma lo mismo.
BASE_PADDING = 2
# Sin acorde no hay cabezas para medir: se supone que con BASE_PADDING espacios quedaría a unas 21 unidades del SVG
# de la armadura.
BARE_CHORD_GAP = 21
# Cuántos espacios invisibles se ponen como máximo antes del acorde.
MAX_STAFF_PADDING = 24


def pick_hand_color(hand: int) -> QColor:
    """Color de la mano; sin mano conocida, la tinta neutra."""
    if hand == HAND_RIGHT:
        return theme.RIGHT_HAND
    if hand == HAND_LEFT:
        return theme.LEFT_HAND
    return theme.TEXT


def pick_note_color(hand: int, is_held: bool) -> QColor:
    """Color de la cabeza: el de la mano, apagado si solo la sostiene el pedal."""
    if not is_held:
        return pick_hand_color(hand)
    return HELD_NOTE_COLORS.get(hand, theme.mix_colors(theme.TEXT, theme.SURFACE, 0.4))


def pick_label_color(hand: int, is_held: bool) -> QColor:
    """Color del nombre de la nota en la anotación."""
    if not is_held:
        return pick_hand_color(hand)
    return HELD_TEXT_COLORS.get(hand, theme.TEXT_HELD)


@dataclass(frozen=True)
class StaffChord:
    """Lo que muestra el pentagrama: pares (altura, mano) tocados, los que solo sostiene el pedal, la tonalidad y si
    el pedal está pisado."""

    sounding: tuple[tuple[int, int], ...] = ()
    held: tuple[tuple[int, int], ...] = ()
    key: Key | None = None
    is_pedal_down: bool = False

    @property
    def pitches(self) -> list[int]:
        return sorted({pitch for pitch, _hand in self.sounding} | {pitch for pitch, _hand in self.held})


@dataclass(frozen=True)
class NoteLabel:
    """Una nota anotada: dónde está su cabeza (en píxeles del widget), su nombre, su función y sus colores."""

    head_y: float
    name: str
    role: str
    color: QColor
    is_held: bool


def stack_label_positions(heads: list[float], bottom: float) -> list[float]:
    """Alturas de las anotaciones (ordenadas como `heads`, que va de arriba abajo): cada una a la altura de su cabeza,
    separadas al menos MIN_LABEL_GAP y sin pasar `bottom` (si la última lo pasa, sube con las de arriba)."""
    positions = list(heads)
    for position in range(1, len(positions)):
        positions[position] = max(positions[position], positions[position - 1] + MIN_LABEL_GAP)
    if positions and positions[-1] > bottom:
        positions[-1] = bottom
        for position in range(len(positions) - 2, -1, -1):
            positions[position] = min(positions[position], positions[position + 1] - MIN_LABEL_GAP)
    return positions


class StaticStaff(QWidget):
    """Dibuja el acorde que se le da con sus anotaciones; solo vuelve a grabar cuando el acorde, la tonalidad, el pedal o
    la cantidad de espacios (según el tamaño) cambian."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        keep_left_to_right(self)
        self.setMinimumHeight(MIN_STAFF_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._chord = StaffChord()
        self._reading: ChordReading | None = None
        self._staff_notes: list[StaffNote] = []
        self._held_pitches: frozenset[int] = frozenset()
        self._drawing: StaffDrawing | None = None
        self._renderer: QSvgRenderer | None = None
        self._padding = -1
        self.last_render_seconds = 0.0
        self._space_width: float | None = None
        self._name_font = theme.tabular_font(14, QFont.Weight.DemiBold)
        self._role_font = theme.tabular_font(12, QFont.Weight.Normal)
        self.set_chord(StaffChord())

    @property
    def chord(self) -> StaffChord:
        return self._chord

    @property
    def notes(self) -> tuple[tuple[int, int], ...]:
        """Todas las notas a la vista (tocadas y sostenidas), ordenadas por altura."""
        return tuple(sorted(self._chord.sounding + self._chord.held))

    @property
    def key(self) -> Key | None:
        return self._chord.key

    @property
    def reading(self) -> ChordReading | None:
        return self._reading

    @property
    def padding(self) -> int:
        return self._padding

    @property
    def drawing(self) -> StaffDrawing | None:
        return self._drawing

    def set_chord(self, chord: StaffChord) -> bool:
        """El acorde a mostrar. Devuelve si cambió (y hubo que volver a leerlo y dibujarlo)."""
        if self._drawing is not None and chord == self._chord:
            return False
        self._chord = chord
        self._reading = read_chord(chord.pitches, chord.key)
        spelled = {note.midi: note for note in self._reading.spelled} if self._reading else {}
        held_pitches = {pitch for pitch, _hand in chord.held}
        self._held_pitches = frozenset(held_pitches)
        self._staff_notes = [
            StaffNote(spelled[pitch], hand, pick_note_color(hand, pitch in held_pitches).name())
            for pitch, hand in sorted(chord.sounding + chord.held) if pitch in spelled]
        self._padding = -1
        self._engrave()
        return True

    def _render(self, padding: int) -> StaffDrawing:
        return render_staff(self._staff_notes, self._chord.key, theme.TEXT_MUTED.name(), padding,
                            self._chord.is_pedal_down)

    def _pick_padding(self) -> int:
        """Los espacios antes del acorde para que quede a unos CHORD_GAP px de la armadura con el pentagrama a todo el
        alto (las líneas no se estiran para llenar el ancho); menos si así no entra en el ancho libre."""
        box_width = max(1.0, self.width() - LABEL_COLUMN_WIDTH)
        box_height = max(1.0, float(self.height()))
        # Con BASE_PADDING espacios se mide la distancia real entre la armadura y el acorde; de ahí en adelante cada
        # espacio suma lo mismo (lo medido una sola vez), así que la cuenta sale con 1 o 2 grabados por acorde nuevo.
        base = self._render(BASE_PADDING)
        if self._space_width is None:
            self._space_width = max(1.0, self._render(BASE_PADDING + 1).width - base.width)
        scale = min(box_height / base.height, box_width / base.width)
        base_gap = (min(x for x, _y in base.heads.values()) - base.signature_right) if base.heads else BARE_CHORD_GAP
        padding = max(0, min(MAX_STAFF_PADDING, BASE_PADDING + round((CHORD_GAP / scale - base_gap) / self._space_width)))
        while padding > 0:
            drawing = self._render(padding)
            if drawing.width / drawing.height * box_height <= box_width:
                break
            padding -= 1
        return padding

    def _engrave(self) -> None:
        """Graba el SVG con los espacios que pide el tamaño actual (de la caché si ya se grabó)."""
        started = time.perf_counter()
        try:
            padding = self._pick_padding()
            if padding == self._padding and self._drawing is not None:
                return
            self._drawing = self._render(padding)
        except EngravingError as error:
            logger.error("No se pudo dibujar el pentagrama fijo: %s", error)
            self._drawing = None
            self._renderer = None
            self.update()
            return
        self._padding = padding
        self.last_render_seconds = time.perf_counter() - started
        self._renderer = QSvgRenderer(QByteArray(self._drawing.svg))
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._engrave()

    def staff_rect(self) -> QRectF:
        """Dónde se pinta el pentagrama: a todo el alto que entre, centrado en vertical, y el grupo (pentagrama, líneas
        guía y anotaciones) centrado en horizontal."""
        if self._drawing is None:
            return QRectF()
        width, height = self._drawing.width, self._drawing.height
        box_width = max(1.0, self.width() - LABEL_COLUMN_WIDTH)
        scale = min(self.height() / height, box_width / width)
        left = max(0.0, (self.width() - width * scale - LABEL_COLUMN_WIDTH) / 2)
        return QRectF(left, (self.height() - height * scale) / 2, width * scale, height * scale)

    def note_labels(self) -> tuple[float, list[NoteLabel]]:
        """Borde derecho del acorde y las anotaciones de cada cabeza (de arriba abajo), en píxeles del widget."""
        drawing, reading = self._drawing, self._reading
        if drawing is None or reading is None or not drawing.heads:
            return 0.0, []
        target = self.staff_rect()
        scale = target.height() / drawing.height
        hands = dict(self._chord.sounding + self._chord.held)
        roles = dict(zip((note.midi for note in reading.spelled), reading.roles, strict=True))
        names = {note.midi: note.name() for note in reading.spelled}
        right_edge = target.left() + max(x + drawing.head_width for x, _y in drawing.heads.values()) * scale
        labels = [NoteLabel(target.top() + y * scale, names[midi], roles.get(midi, ""),
                            pick_label_color(hands.get(midi, 0), midi in self._held_pitches), midi in self._held_pitches)
                  for midi, (_x, y) in drawing.heads.items() if midi in names]
        labels.sort(key=lambda label: label.head_y)
        return right_edge, labels

    def label_left(self) -> float:
        """Dónde empieza el nombre de cada nota, en píxeles del widget: un poco después del final real de las líneas
        del pentagrama (el borde derecho del dibujo recortado)."""
        return self.staff_rect().right() + LABEL_OFFSET

    def paintEvent(self, event) -> None:
        if self._renderer is None or self._drawing is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        target = self.staff_rect()
        # Verovio marca su SVG con overflow visible y QtSvg pinta fuera del viewBox: sin este recorte, las líneas del
        # pentagrama seguirían de largo por debajo de las anotaciones.
        painter.save()
        painter.setClipRect(target)
        self._renderer.render(painter, target)
        painter.restore()
        self._paint_labels(painter, target)

    def _paint_labels(self, painter: QPainter, target: QRectF) -> None:
        right_edge, labels = self.note_labels()
        if not labels:
            return
        label_x = self.label_left()
        positions = stack_label_positions([label.head_y for label in labels],
                                          target.bottom() - LABEL_BOTTOM_MARGIN)
        # La línea guía arranca después de donde terminan las líneas del pentagrama, no encima de ellas.
        start_x, end_x = max(right_edge, target.right()) + GUIDE_START_GAP, label_x - GUIDE_END_GAP
        bend_x = start_x + GUIDE_BEND * (end_x - start_x)
        name_metrics = QFontMetricsF(self._name_font)
        role_metrics = QFontMetricsF(self._role_font)
        for label, label_y in zip(labels, positions, strict=False):
            guide = QPainterPath(QPointF(start_x, label.head_y))
            guide.lineTo(bend_x, label.head_y)
            guide.lineTo(end_x, label_y)
            painter.setOpacity(GUIDE_OPACITY)
            painter.setPen(QPen(label.color, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(guide)
            painter.setOpacity(1.0)
            painter.setFont(self._name_font)
            painter.setPen(label.color)
            name_rect = QRectF(label_x, label_y - name_metrics.height() / 2, NOTE_NAME_WIDTH + 24, name_metrics.height())
            painter.drawText(name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label.name)
            if not label.role:
                continue
            role_x = label_x + max(NOTE_NAME_WIDTH, name_metrics.horizontalAdvance(label.name)) + LABEL_SPACING
            role_width = role_metrics.horizontalAdvance(label.role) + 2 * ROLE_PADDING + 2
            role_rect = QRectF(role_x + 0.5, label_y - ROLE_LINE_HEIGHT / 2 - 0.5, role_width - 1, ROLE_LINE_HEIGHT + 1)
            painter.setPen(QPen(theme.BORDER if label.is_held else theme.BORDER_STRONG, 1.0))
            painter.drawRoundedRect(role_rect, ROLE_RADIUS, ROLE_RADIUS)
            painter.setFont(self._role_font)
            painter.setPen(theme.TEXT_FAINT if label.is_held else theme.TEXT_MUTED)
            painter.drawText(role_rect, Qt.AlignmentFlag.AlignCenter, label.role)
