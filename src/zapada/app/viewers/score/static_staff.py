"""Fixed grand staff (treble and bass clef with a brace) with the notes sounding now, without measures or cursor, and
each note annotated beside with its name and its function in the chord.

The notes are spelled with the spelling of `read_chord` (with the chosen key) and drawn with Verovio in the same
process (`staff_mei`); the SVG is painted with QSvgRenderer and the annotations (leader lines, name and function)
with QPainter, from the position of each head Verovio leaves in the SVG. The notes only the pedal holds go in the
dimmed color of their hand and, with the pedal down, "Ped." shows below.
"""
from __future__ import annotations

import logging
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
# Width reserved right of the staff for the annotations (name and function of each note).
LABEL_COLUMN_WIDTH = 136
# Distance from the end of the lines to the annotation column.
LABEL_OFFSET = 32
# Fixed width of the note name, so the functions line up.
NOTE_NAME_WIDTH = 36
# Gap between the name and the function, and minimum vertical gap between two annotations.
LABEL_SPACING = 8
MIN_LABEL_GAP = 24
# Bottom margin the last annotation does not pass.
LABEL_BOTTOM_MARGIN = 12
# The leader line leaves the right edge of the chord, runs horizontally and bends toward the annotation at this
# fraction.
GUIDE_START_GAP = 6
GUIDE_END_GAP = 8
GUIDE_BEND = 0.55
GUIDE_OPACITY = 0.6
# Function label: line height, horizontal padding and border radius.
ROLE_LINE_HEIGHT = 16
ROLE_PADDING = 5
ROLE_RADIUS = 4
# Colors of a note only the pedal holds, per hand: the head and the name (the tones are in `theme`).
HELD_NOTE_COLORS = {HAND_RIGHT: theme.RIGHT_HAND_HELD, HAND_LEFT: theme.LEFT_HAND_HELD}
HELD_TEXT_COLORS = {HAND_RIGHT: theme.RIGHT_HAND_HELD_TEXT, HAND_LEFT: theme.LEFT_HAND_HELD_TEXT}
# Wanted distance, in pixels, between the key signature and the chord; the lines end shortly after the chord.
CHORD_GAP = 120
# The first spaces barely move the chord (Verovio already leaves that room): from this one on, each adds the same.
BASE_PADDING = 2
# Without a chord there are no heads to measure: with BASE_PADDING spaces it is assumed to sit about 21 SVG units from
# the key signature.
BARE_CHORD_GAP = 21
# The most invisible spaces put before the chord.
MAX_STAFF_PADDING = 24


def pick_hand_color(hand: int) -> QColor:
    """Color of the hand; without a known hand, the neutral ink."""
    if hand == HAND_RIGHT:
        return theme.RIGHT_HAND
    if hand == HAND_LEFT:
        return theme.LEFT_HAND
    return theme.TEXT


def pick_note_color(hand: int, is_held: bool) -> QColor:
    """Color of the head: that of the hand, dimmed if only the pedal holds it."""
    if not is_held:
        return pick_hand_color(hand)
    return HELD_NOTE_COLORS.get(hand, theme.mix_colors(theme.TEXT, theme.SURFACE, 0.4))


def pick_label_color(hand: int, is_held: bool) -> QColor:
    """Color of the note name in the annotation."""
    if not is_held:
        return pick_hand_color(hand)
    return HELD_TEXT_COLORS.get(hand, theme.TEXT_HELD)


@dataclass(frozen=True)
class StaffChord:
    """What the staff shows: played (pitch, hand) pairs, those only the pedal holds, the key and whether the pedal is
    down."""

    sounding: tuple[tuple[int, int], ...] = ()
    held: tuple[tuple[int, int], ...] = ()
    key: Key | None = None
    is_pedal_down: bool = False

    @property
    def pitches(self) -> list[int]:
        return sorted({pitch for pitch, _hand in self.sounding} | {pitch for pitch, _hand in self.held})


@dataclass(frozen=True)
class NoteLabel:
    """An annotated note: where its head is (in widget pixels), its name, its function and its colors."""

    head_y: float
    name: str
    role: str
    color: QColor
    is_held: bool


def stack_label_positions(heads: list[float], bottom: float) -> list[float]:
    """Heights of the annotations (sorted like `heads`, which goes from top to bottom): each at the height of its
    head, at least MIN_LABEL_GAP apart and without passing `bottom` (if the last one passes it, it rises with the
    ones above)."""
    positions = list(heads)
    for position in range(1, len(positions)):
        positions[position] = max(positions[position], positions[position - 1] + MIN_LABEL_GAP)
    if positions and positions[-1] > bottom:
        positions[-1] = bottom
        for position in range(len(positions) - 2, -1, -1):
            positions[position] = min(positions[position], positions[position + 1] - MIN_LABEL_GAP)
    return positions


class StaticStaff(QWidget):
    """Draws the given chord with its annotations; it only engraves again when the chord, the key, the pedal or the
    number of spaces (from the size) change."""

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
        self._space_width: float | None = None
        self._name_font = theme.tabular_font(14, QFont.Weight.DemiBold)
        self._role_font = theme.tabular_font(12, QFont.Weight.Normal)
        self.set_chord(StaffChord())

    @property
    def chord(self) -> StaffChord:
        return self._chord

    @property
    def notes(self) -> tuple[tuple[int, int], ...]:
        """All the visible notes (played and held), sorted by pitch."""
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
        """The chord to show. Returns whether it changed (and had to be read and drawn again)."""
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
        """The spaces before the chord so it sits about CHORD_GAP px from the key signature with the staff at full
        height (the lines do not stretch to fill the width); fewer if that does not fit in the free width."""
        box_width = max(1.0, self.width() - LABEL_COLUMN_WIDTH)
        box_height = max(1.0, float(self.height()))
        # With BASE_PADDING spaces the real distance between the key signature and the chord is measured; from there
        # each space adds the same width (measured once), so both the wanted padding and the widest one that fits come
        # from that sum and the check below usually engraves once more per new chord.
        base = self._render(BASE_PADDING)
        if self._space_width is None:
            self._space_width = max(1.0, self._render(BASE_PADDING + 1).width - base.width)
        scale = min(box_height / base.height, box_width / base.width)
        base_gap = (min(x for x, _y in base.heads.values()) - base.signature_right) if base.heads else BARE_CHORD_GAP
        wanted = BASE_PADDING + round((CHORD_GAP / scale - base_gap) / self._space_width)
        fitting = BASE_PADDING + int((box_width * base.height / box_height - base.width) // self._space_width)
        padding = max(0, min(MAX_STAFF_PADDING, wanted, fitting))
        while padding > 0:
            drawing = self._render(padding)
            if drawing.width / drawing.height * box_height <= box_width:
                break
            padding -= 1
        return padding

    def _engrave(self) -> None:
        """Engraves the SVG with the spaces the current size asks for (from the cache if it was engraved)."""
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
        self._renderer = QSvgRenderer(QByteArray(self._drawing.svg))
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._engrave()

    def staff_rect(self) -> QRectF:
        """Where the staff is painted: at the full height that fits, centered vertically, and the group (staff,
        leader lines and annotations) centered horizontally."""
        if self._drawing is None:
            return QRectF()
        width, height = self._drawing.width, self._drawing.height
        box_width = max(1.0, self.width() - LABEL_COLUMN_WIDTH)
        scale = min(self.height() / height, box_width / width)
        left = max(0.0, (self.width() - width * scale - LABEL_COLUMN_WIDTH) / 2)
        return QRectF(left, (self.height() - height * scale) / 2, width * scale, height * scale)

    def note_labels(self) -> tuple[float, list[NoteLabel]]:
        """Right edge of the chord and the annotations of each head (from top to bottom), in widget pixels."""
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
                            pick_label_color(hands.get(midi, 0), midi in self._held_pitches),
                            midi in self._held_pitches)
                  for midi, (_x, y) in drawing.heads.items() if midi in names]
        labels.sort(key=lambda label: label.head_y)
        return right_edge, labels

    def label_left(self) -> float:
        """Where the name of each note starts, in widget pixels: a little after the real end of the staff lines (the
        right edge of the clipped drawing)."""
        return self.staff_rect().right() + LABEL_OFFSET

    def paintEvent(self, event) -> None:
        if self._renderer is None or self._drawing is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        target = self.staff_rect()
        # Verovio marks its SVG with visible overflow and QtSvg paints outside the viewBox: without this clip, the staff
        # lines would run on under the annotations.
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
        # The leader line starts after where the staff lines end, not over them.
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
            name_rect = QRectF(label_x, label_y - name_metrics.height() / 2, NOTE_NAME_WIDTH + 24,
                               name_metrics.height())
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
