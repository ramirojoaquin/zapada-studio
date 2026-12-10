"""Rollo de un visor de instrumento (VIS-28): reemplaza el carril de tiempo con las notas en un pianoroll chico, en sus
2 versiones, Scroll (horizontal, el tiempo corre hacia la izquierda) y Falling (las notas caen hacia el panel del
instrumento). Cumple la interfaz de carril de `time_lane` (`set_notes`, `preferred_height`, `paint`, `time_at_x`) y
agrega `time_at_point`, porque en Falling el tiempo va en vertical.

El rollo no sabe de instrumentos: recibe `RollNotes` (inicio, fin, altura y línea de cada nota) que arma cada visor.
Tiene su propio eje de alturas, un teclado chico, acotado al rango de la parte más un margen. Una sección con N líneas
es un solo rollo con N tonos del color de la parte, no N rollos.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFont

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch, QuadRenderer, TextAtlas, clip_rects, premultiplied, snap_rects
from zapada.app.viewers.note_index import BLACK_KEY_SHARE, HAND_LEFT, HAND_RIGHT, VisibleNotes
from zapada.app.viewers.time_window import falling_lookahead, window_bounds
from zapada.instruments.keyboard_geometry import HIGHEST_PITCH, KEY_COUNT, LOWEST_PITCH, UNIT_LAYOUT, is_black_key
from zapada.works.view_state import ROLL_MODES

SCROLL, FALLING = ROLL_MODES
KEYBOARD_GUTTER = 34.0
KEYBOARD_STRIP = 22.0
RANGE_MARGIN = 2
MIN_PITCH_ROWS = 25
ROW_PIXELS = 7.0
MIN_SCROLL_HEIGHT = 96.0
MIN_FALLING_HEIGHT = 140.0
ALPHA_FUTURE, ALPHA_PAST = 0.8, 0.4
NOTE_RADIUS = 3.0
NOTE_GAP = 1.5
MIN_NOTE_LENGTH = 3.0
LABEL_PIXEL_SIZE = 9
MIN_LABEL_ROW = 6.0
UNKNOWN_VELOCITY_ALPHA = 215
MIN_ALPHA = 70
MAX_ALPHA = 255


def velocity_alpha(velocities: np.ndarray) -> np.ndarray:
    """The opacity (0 to 1) of each note from its MIDI velocity (1 to 127); an unknown one (0) gets a fixed opacity."""
    velocity = velocities.astype(np.float64)
    return np.where(velocity <= 0, UNKNOWN_VELOCITY_ALPHA,
                    (MIN_ALPHA + (MAX_ALPHA - MIN_ALPHA) * np.minimum(velocity, 127) / 127).astype(np.int64)) / 255.0


def build_roll_notes(visible: VisibleNotes, hands: np.ndarray | None, layer_color: QColor, plot: QRectF,
                     window_start: float, seconds_to_x: float, row_height: float,
                     transpose: int = 0, top_pitch: int = HIGHEST_PITCH,
                     pitch_count: int = KEY_COUNT) -> tuple[np.ndarray, np.ndarray]:
    """Rectangles and premultiplied colors of the visible notes of a layer (without Python loops).

    The color is that of the hand when known (right amber, left sky blue) and the layer's otherwise; the opacity comes
    from the MIDI velocity (1 to 127), and an unknown one (0, a video source) gets a fixed opacity. `transpose` raises
    the rows by that many semitones; the ones that leave the 88 keys fall outside the area and are clipped.
    `top_pitch` and `pitch_count` bound the pitch axis (the 88 keys by default): the roll of an instrument viewer
    shows only the range of the part."""
    x0 = plot.left() + (visible.starts - window_start) * seconds_to_x
    width = np.maximum(2.0, (visible.ends - visible.starts) * seconds_to_x - 1.0)
    top = plot.top() + (top_pitch - visible.pitches.astype(np.float64) - transpose) * plot.height() / pitch_count + 0.5
    height = np.full(len(x0), max(1.0, row_height - 1.0))
    rects = np.stack([x0, top, width, height], axis=1)
    alpha = velocity_alpha(visible.velocities)
    bases = np.array([[color.redF(), color.greenF(), color.blueF()] for color in
                      (layer_color, theme.RIGHT_HAND, theme.LEFT_HAND)])
    choice = np.zeros(len(x0), dtype=np.int64)
    if hands is not None:
        choice = np.where(hands == HAND_RIGHT, 1, np.where(hands == HAND_LEFT, 2, 0))
    colors = np.empty((len(x0), 4), dtype=np.float32)
    colors[:, :3] = bases[choice] * alpha[:, None]
    colors[:, 3] = alpha
    return rects, colors


@dataclass(frozen=True)
class RollNotes:
    """Las notas del rollo, ordenadas por inicio: inicio y fin en segundos, altura MIDI (la que se ve, ya con la
    transposición del visor), velocity (0 si se desconoce) y línea de cada una (índice en `tones`, uno por línea de
    la sección)."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    pitches: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    velocities: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    lines: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    tones: tuple[QColor, ...] = ()

    def __len__(self) -> int:
        return len(self.starts)


def build_roll_lane_notes(starts, ends, pitches, lines, tones: tuple[QColor, ...], velocities=None) -> RollNotes:
    """`RollNotes` ordenadas por inicio a partir de listas o arreglos."""
    starts = np.asarray(starts, dtype=np.float64)
    order = np.argsort(starts, kind="stable")
    velocities = np.zeros(len(starts), dtype=np.int16) if velocities is None else np.asarray(velocities)
    return RollNotes(starts[order], np.asarray(ends, dtype=np.float64)[order],
                     np.asarray(pitches, dtype=np.int16)[order], velocities.astype(np.int16)[order],
                     np.asarray(lines, dtype=np.int32)[order], tuple(QColor(tone) for tone in tones))


def line_shades(color: QColor, count: int) -> tuple[QColor, ...]:
    """Un tono del color de la parte por línea de la sección: la 1 (la más aguda) la más clara."""
    hue, saturation, value, alpha = color.getHsvF()
    if count < 2:
        return (QColor(color),) * count
    return tuple(QColor.fromHsvF(max(hue, 0.0), saturation * (0.55 + 0.45 * step / (count - 1)),
                                 max(0.45, value * (1.0 - 0.45 * step / (count - 1))), alpha)
                 for step in range(count))


def pitch_range(pitches: np.ndarray) -> tuple[int, int]:
    """Del más grave al más agudo que se muestra: el rango de la parte más un margen, de al menos
    `MIN_PITCH_ROWS` filas (cerca de 2 octavas) y dentro de las 88 teclas."""
    if not len(pitches):
        return 55, 79
    low, high = int(pitches.min()) - RANGE_MARGIN, int(pitches.max()) + RANGE_MARGIN
    missing = MIN_PITCH_ROWS - (high - low + 1)
    if missing > 0:
        low -= missing // 2
        high += missing - missing // 2
    low, high = max(LOWEST_PITCH, low), min(HIGHEST_PITCH, high)
    if high - low + 1 < MIN_PITCH_ROWS:
        low, high = (LOWEST_PITCH, LOWEST_PITCH + MIN_PITCH_ROWS - 1) if low == LOWEST_PITCH \
            else (HIGHEST_PITCH - MIN_PITCH_ROWS + 1, HIGHEST_PITCH)
    return low, high


def key_columns(low: int, high: int, width: float) -> tuple[np.ndarray, np.ndarray]:
    """(x, ancho) de las teclas de `low` a `high` con la disposición del piano repartida en `width` píxeles."""
    layout = np.array(UNIT_LAYOUT[low - LOWEST_PITCH:high - LOWEST_PITCH + 1], dtype=np.float64)
    left = float(layout[:, 0].min())
    scale = width / float((layout[:, 0] + layout[:, 1]).max() - left)
    return (layout[:, 0] - left) * scale, layout[:, 1] * scale


class RollLane:
    """Carril de rollo, en Scroll o en Falling."""

    def __init__(self, key: str) -> None:
        font = QFont()
        font.setPixelSize(LABEL_PIXEL_SIZE)
        self._labels = TextAtlas(font, f"{key}.roll-lane")
        self.mode = SCROLL
        self.notes = RollNotes()
        self.transpose = 0
        self._low, self._high = pitch_range(self.notes.pitches)

    def set_mode(self, mode: str) -> None:
        self.mode = mode

    def set_notes(self, notes: RollNotes) -> None:
        self.notes = notes
        self._refresh_range()

    def set_transpose(self, semitones: int) -> None:
        self.transpose = semitones
        self._refresh_range()

    def _refresh_range(self) -> None:
        self._low, self._high = pitch_range(self.notes.pitches.astype(np.int64) + self.transpose)

    @property
    def row_count(self) -> int:
        return self._high - self._low + 1

    def preferred_height(self, available: float) -> float:
        if self.mode == FALLING:
            return max(MIN_FALLING_HEIGHT, available * 0.5)
        return min(max(MIN_SCROLL_HEIGHT, self.row_count * ROW_PIXELS), max(MIN_SCROLL_HEIGHT, available * 0.5))

    def plot_rect(self, rect: QRectF) -> QRectF:
        """Donde van las notas: sin el teclado de la izquierda (Scroll) ni la tira de teclas de abajo (Falling)."""
        if self.mode == FALLING:
            return QRectF(rect.left(), rect.top(), rect.width(), max(1.0, rect.height() - KEYBOARD_STRIP))
        return QRectF(rect.left() + KEYBOARD_GUTTER, rect.top(), max(1.0, rect.width() - KEYBOARD_GUTTER),
                      rect.height())

    def lookahead(self, window_seconds: float) -> float:
        """Segundos que caen en Falling: lo que en Scroll queda a la derecha del cabezal."""
        return falling_lookahead(window_seconds)

    def time_at_x(self, x: float, rect: QRectF, now: float, window_seconds: float) -> float:
        plot = self.plot_rect(rect)
        start, end = window_bounds(now, window_seconds)
        return start + (x - plot.left()) / max(1.0, plot.width()) * (end - start)

    def time_at_point(self, x: float, y: float, rect: QRectF, now: float, window_seconds: float) -> float:
        """El tiempo de un punto del rollo: por x en Scroll, por y en Falling (más arriba, más adelante)."""
        if self.mode == SCROLL:
            return self.time_at_x(x, rect, now, window_seconds)
        plot = self.plot_rect(rect)
        return now + (plot.bottom() - y) / plot.height() * self.lookahead(window_seconds)

    def paint(self, batch: QuadBatch, renderer: QuadRenderer, rect: QRectF, now: float, window_seconds: float,
              ratio: float) -> None:
        batch.add_rect(rect.left(), rect.top(), rect.width(), rect.height(), theme.SURFACE)
        if self.mode == FALLING:
            self._paint_falling(batch, rect, now, window_seconds, ratio)
        else:
            self._paint_scroll(batch, rect, now, window_seconds, ratio)
        self._labels.register(renderer)

    # Notas.

    def _visible(self, start: float, end: float) -> tuple[VisibleNotes, np.ndarray]:
        notes = self.notes
        if not len(notes):
            return VisibleNotes(np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int16),
                                np.zeros(0, dtype=np.int16)), np.zeros(0, dtype=np.int32)
        first = int(np.searchsorted(notes.starts, start - float((notes.ends - notes.starts).max()), side="left"))
        last = int(np.searchsorted(notes.starts, end, side="right"))
        keep = notes.ends[first:last] >= start
        pitches = (notes.pitches[first:last].astype(np.int64) + self.transpose)[keep]
        visible = VisibleNotes(notes.starts[first:last][keep], notes.ends[first:last][keep], pitches,
                               notes.velocities[first:last][keep])
        return visible, notes.lines[first:last][keep]

    def _tone(self, line: int) -> QColor:
        tones = self.notes.tones
        return tones[min(line, len(tones) - 1)] if tones else QColor(theme.RIGHT_HAND)

    def _colors(self, visible: VisibleNotes, lines: np.ndarray, now: float) -> np.ndarray:
        """Colores premultiplicados: el tono de la línea, con la fuerza de la nota y más apagado lo ya tocado."""
        tones = self.notes.tones or (QColor(theme.RIGHT_HAND),)
        bases = np.array([[tone.redF(), tone.greenF(), tone.blueF()] for tone in tones])
        alpha = velocity_alpha(visible.velocities)
        alpha = alpha * np.where(visible.starts <= now, np.where(visible.ends > now, 1.0, ALPHA_PAST), ALPHA_FUTURE)
        colors = np.empty((len(alpha), 4), dtype=np.float32)
        colors[:, :3] = bases[np.minimum(lines, len(tones) - 1)] * alpha[:, None]
        colors[:, 3] = alpha
        return colors

    def _sounding(self, now: float) -> np.ndarray:
        """Las notas que suenan en `now`: (altura, línea) por fila."""
        notes = self.notes
        playing = (notes.starts <= now) & (notes.ends > now)
        return np.stack([notes.pitches[playing].astype(np.int64) + self.transpose,
                         notes.lines[playing].astype(np.int64)], axis=1)

    @staticmethod
    def _add_snapped(batch: QuadBatch, rects: np.ndarray, colors, clip: QRectF, ratio: float,
                     radius: float = 0.0) -> None:
        if not len(rects):
            return
        clipped, _uvs, keep = clip_rects(snap_rects(rects, ratio), None, clip)
        if len(clipped):
            colors = np.asarray(colors, dtype=np.float32)
            batch.add_shapes(clipped, colors if colors.ndim == 1 else colors[keep], radius=radius)

    # Scroll.

    def _paint_scroll(self, batch: QuadBatch, rect: QRectF, now: float, window_seconds: float, ratio: float) -> None:
        plot = self.plot_rect(rect)
        rows = self.row_count
        row_height = plot.height() / rows
        pitches = np.arange(self._high, self._low - 1, -1)
        tops = plot.top() + np.arange(rows) * row_height
        is_black = np.array([is_black_key(int(pitch)) for pitch in pitches])
        row_rects = np.stack([np.full(rows, plot.left()), tops, np.full(rows, plot.width()),
                              np.full(rows, row_height)], axis=1)
        row_colors = np.where(is_black[:, None], premultiplied(theme.ROLL_BLACK_ROW),
                              premultiplied(theme.ROLL_WHITE_ROW))
        self._add_snapped(batch, row_rects, row_colors, plot, ratio)
        is_c = pitches % 12 == 0
        count = int(is_c.sum())
        octave_lines = np.stack([np.full(count, plot.left()), tops[is_c] + row_height - 0.5,
                                 np.full(count, plot.width()), np.ones(count)], axis=1)
        self._add_snapped(batch, octave_lines, premultiplied(theme.ROLL_OCTAVE_LINE), plot, ratio)
        start, end = window_bounds(now, window_seconds)
        seconds_to_x = plot.width() / (end - start)
        visible, lines_of = self._visible(start, end)
        if len(visible):
            rects, _colors = build_roll_notes(visible, None, theme.RIGHT_HAND, plot, start, seconds_to_x, row_height,
                                              top_pitch=self._high, pitch_count=rows)
            self._add_snapped(batch, rects, self._colors(visible, lines_of, now), plot, ratio, NOTE_RADIUS)
        playhead = plot.left() + (now - start) * seconds_to_x
        self._add_snapped(batch, np.array([[playhead - 1.0, plot.top(), 2.0, plot.height()]]),
                          premultiplied(theme.DANGER), plot, ratio)
        self._paint_side_keys(batch, rect, plot, pitches, tops, row_height, now, ratio)

    def _paint_side_keys(self, batch: QuadBatch, rect: QRectF, plot: QRectF, pitches: np.ndarray, tops: np.ndarray,
                         row_height: float, now: float, ratio: float) -> None:
        """El teclado chico de la izquierda: teclas blancas y negras de las filas, las que suenan con el tono de su
        línea y el nombre de cada Do."""
        rows = len(pitches)
        is_black = np.array([is_black_key(int(pitch)) for pitch in pitches])
        left, width = rect.left(), KEYBOARD_GUTTER
        keys = np.stack([np.full(rows, left), tops, np.where(is_black, width * BLACK_KEY_SHARE, width),
                         np.full(rows, row_height)], axis=1)
        base = np.stack([np.full(rows, left), tops, np.full(rows, width), np.full(rows, row_height)], axis=1)
        gutter = QRectF(left, plot.top(), width, plot.height())
        self._add_snapped(batch, base, premultiplied(theme.KEY_WHITE_SHADE), gutter, ratio)
        self._add_snapped(batch, keys, np.where(is_black[:, None], premultiplied(theme.KEY_BLACK),
                                                premultiplied(theme.KEY_WHITE)), gutter, ratio)
        for pitch, line in self._sounding(now):
            if self._low <= pitch <= self._high:
                top = plot.top() + (self._high - int(pitch)) * row_height
                self._add_snapped(batch, np.array([[left, top, width, row_height]]),
                                  premultiplied(self._tone(int(line))), gutter, ratio)
        if row_height >= MIN_LABEL_ROW:
            for pitch, top in zip(pitches, tops, strict=False):
                if pitch % 12 == 0:
                    self._labels.add_text(batch, f"C{pitch // 12 - 1}", left + width - 22.0, top + row_height - 1.0,
                                          theme.KEY_LABEL, ratio)
        batch.add_rect(left + width, plot.top(), 1.0, plot.height(), theme.BORDER)

    # Falling.

    def _paint_falling(self, batch: QuadBatch, rect: QRectF, now: float, window_seconds: float, ratio: float) -> None:
        plot = self.plot_rect(rect)
        pitches = np.arange(self._low, self._high + 1)
        xs, widths = key_columns(self._low, self._high, plot.width())
        xs = xs + plot.left()
        is_black = np.array([is_black_key(int(pitch)) for pitch in pitches])
        column_rects = np.stack([xs, np.full(len(xs), plot.top()), widths, np.full(len(xs), plot.height())], axis=1)
        self._add_snapped(batch, column_rects, np.where(is_black[:, None], premultiplied(theme.ROLL_BLACK_ROW),
                                                        premultiplied(theme.ROLL_WHITE_ROW)), plot, ratio)
        octave = pitches % 12 == 0
        count = int(octave.sum())
        divider = np.stack([xs[octave], np.full(count, plot.top()), np.ones(count), np.full(count, plot.height())],
                           axis=1)
        self._add_snapped(batch, divider, premultiplied(theme.ROLL_OCTAVE_LINE), plot, ratio)
        lookahead = self.lookahead(window_seconds)
        visible, lines_of = self._visible(now, now + lookahead)
        if len(visible):
            column = visible.pitches - self._low
            inside = (column >= 0) & (column < len(pitches))
            column = np.where(inside, column, 0)
            pixels_per_second = plot.height() / lookahead
            bottom = plot.bottom() - (visible.starts - now) * pixels_per_second - NOTE_GAP
            top = plot.bottom() - (visible.ends - now) * pixels_per_second
            top = np.where(bottom - top < MIN_NOTE_LENGTH, bottom - MIN_NOTE_LENGTH, top)
            rects = np.stack([xs[column] + 1.0, top, np.maximum(1.0, widths[column] - 2.0), bottom - top], axis=1)
            colors = self._colors(visible, lines_of, now)
            self._add_snapped(batch, rects[inside], colors[inside], plot, ratio, NOTE_RADIUS)
        self._add_snapped(batch, np.array([[plot.left(), plot.bottom() - 1.0, plot.width(), 1.0]]),
                          premultiplied(theme.DANGER), plot, ratio)
        self._paint_bottom_keys(batch, rect, plot, pitches, xs, widths, is_black, now, ratio)

    def _paint_bottom_keys(self, batch: QuadBatch, rect: QRectF, plot: QRectF, pitches: np.ndarray, xs: np.ndarray,
                           widths: np.ndarray, is_black: np.ndarray, now: float, ratio: float) -> None:
        """La tira de teclas de abajo, donde apoyan las notas: las que suenan con el tono de su línea."""
        strip = QRectF(rect.left(), plot.bottom(), rect.width(), KEYBOARD_STRIP)
        top, height = strip.top(), strip.height()
        white = ~is_black
        count = int(white.sum())
        white_rects = np.stack([xs[white], np.full(count, top), widths[white], np.full(count, height)], axis=1)
        self._add_snapped(batch, white_rects, premultiplied(theme.KEY_WHITE), strip, ratio)
        gaps = np.stack([xs[white], np.full(count, top), np.ones(count), np.full(count, height)], axis=1)
        self._add_snapped(batch, gaps, premultiplied(theme.KEY_WHITE_SHADE), strip, ratio)
        count = int(is_black.sum())
        black_rects = np.stack([xs[is_black], np.full(count, top), widths[is_black],
                                np.full(count, height * BLACK_KEY_SHARE)], axis=1)
        self._add_snapped(batch, black_rects, premultiplied(theme.KEY_BLACK), strip, ratio)
        for pitch, line in self._sounding(now):
            if self._low <= pitch <= self._high:
                column = int(pitch) - self._low
                key_height = height * BLACK_KEY_SHARE if is_black[column] else height
                self._add_snapped(batch, np.array([[xs[column], top, widths[column], key_height]]),
                                  premultiplied(self._tone(int(line))), strip, ratio)
        for column in np.flatnonzero(pitches % 12 == 0):
            if widths[column] >= 8.0:
                self._labels.add_text(batch, f"C{pitches[column] // 12 - 1}", xs[column] + 1.0, top + height - 2.0,
                                      theme.KEY_LABEL, ratio)
