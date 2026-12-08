"""Carril de tiempo de un visor de instrumento (VIS-23, VIS-27): las notas que vienen en renglones, cada una una
barra del largo de su duración con su rótulo, y el cabezal. Es independiente del panel del instrumento para que otro
carril (el rollo en sus 2 versiones) lo reemplace sin tocar el resto del visor. `ChipLane` es el otro carril con la
misma interfaz: las fichas de los visores de vientos, con un renglón por línea de una sección.

Interfaz de un carril (la que cumple `TimeLane`, y lo que tendría que cumplir un carril de rollo):

- `set_notes(notes: LaneNotes)`: las notas de la parte, ya con su renglón, rótulo y color (qué se muestra lo decide
  quien arma el `LaneNotes`; el carril no sabe de instrumentos).
- `preferred_height(available: float) -> float`: el alto que pide dado el alto total del visor.
- `paint(batch, renderer, rect, now, window_seconds, ratio)`: suma sus formas al `QuadBatch` dentro de `rect`.
- `time_at_x(x, rect, now, window_seconds) -> float`: el tiempo que corresponde a una x de la pantalla (clic para ir
  a ese momento).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFont

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch, QuadRenderer, TextAtlas, premultiplied
from zapada.app.viewers.piano.piano_roll import window_bounds

ROW_HEIGHT = 20.0
LANE_PADDING = 4.0
GUTTER_WIDTH = 46.0
BAR_INSET = 2.5
BAR_RADIUS = 4.0
LABEL_PADDING = 5.0
FONT_PIXEL_SIZE = 11
ALPHA_NOW, ALPHA_NEXT, ALPHA_PAST = 255, 185, 80
SEPARATOR_HEIGHT = 1.0


@dataclass(frozen=True)
class LaneRow:
    """Un renglón: su título (texto corto en la columna de la izquierda), su color (RGBA, 0 sin color) y el grupo al
    que pertenece (una línea más marcada separa un grupo del siguiente)."""

    title: str
    color_rgba: int = 0
    group: int = 0


@dataclass(frozen=True)
class LaneNotes:
    """Lo que dibuja un carril: renglones y, por nota, su renglón, inicio, fin (segundos), rótulo y color (RGBA)."""

    rows: tuple[LaneRow, ...] = ()
    row_indexes: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    labels: tuple[str, ...] = ()
    colors: tuple[int, ...] = ()


def bar_rect(row_top: float, row_height: float, x_start: float, x_end: float, label_width: float) -> tuple[float, float, float, float]:
    """(x, y, ancho, alto) de la barra de una nota: del largo de su duración, y nunca más angosta que su rótulo."""
    width = max(x_end - x_start, label_width + 2 * LABEL_PADDING)
    return x_start, row_top + BAR_INSET, width, row_height - 2 * BAR_INSET


class TimeLane:
    """Carril de tiempo de barras por renglón."""

    def __init__(self, key: str) -> None:
        font = QFont()
        font.setPixelSize(FONT_PIXEL_SIZE)
        font.setBold(True)
        self._labels = TextAtlas(font, f"{key}.lane")
        self._titles = TextAtlas(font, f"{key}.lane-titles")
        self.notes = LaneNotes()

    def set_notes(self, notes: LaneNotes) -> None:
        self.notes = notes

    def preferred_height(self, available: float) -> float:
        needed = len(self.notes.rows) * ROW_HEIGHT + 2 * LANE_PADDING
        return min(needed, max(ROW_HEIGHT * 2, available * 0.5))

    def time_at_x(self, x: float, rect: QRectF, now: float, window_seconds: float) -> float:
        start, end = window_bounds(now, window_seconds)
        left = rect.left() + GUTTER_WIDTH
        return start + (x - left) / max(1.0, rect.right() - left) * (end - start)

    def paint(self, batch: QuadBatch, renderer: QuadRenderer, rect: QRectF, now: float, window_seconds: float,
              ratio: float) -> None:
        batch.add_rect(rect.left(), rect.top(), rect.width(), rect.height(), theme.SURFACE)
        batch.add_rect(rect.left(), rect.top(), rect.width(), SEPARATOR_HEIGHT, theme.BORDER)
        rows = self.notes.rows
        if rows:
            row_height = (rect.height() - 2 * LANE_PADDING) / len(rows)
            self._paint_rows(batch, rect, row_height, ratio)
            self._paint_bars(batch, rect, row_height, now, window_seconds, ratio)
        left = rect.left() + GUTTER_WIDTH
        start, end = window_bounds(now, window_seconds)
        playhead_x = left + (now - start) / (end - start) * (rect.right() - left)
        batch.add_rect(playhead_x - 1.0, rect.top(), 2.0, rect.height(), theme.DANGER)
        self._labels.register(renderer)
        self._titles.register(renderer)

    def _paint_rows(self, batch: QuadBatch, rect: QRectF, row_height: float, ratio: float) -> None:
        for index, row in enumerate(self.notes.rows):
            top = rect.top() + LANE_PADDING + index * row_height
            if index % 2:
                batch.add_rect(rect.left() + GUTTER_WIDTH, top, rect.width() - GUTTER_WIDTH, row_height,
                               theme.SURFACE_RAISED)
            if index and row.group != self.notes.rows[index - 1].group:
                batch.add_rect(rect.left(), top - 0.5, rect.width(), 1.5, theme.BORDER_STRONG)
            color = QColor.fromRgba(row.color_rgba) if row.color_rgba else QColor(theme.TEXT_MUTED)
            width = self._titles.entry(row.title, color, ratio).logical_width
            self._titles.add_text(batch, row.title, rect.left() + GUTTER_WIDTH - width - LABEL_PADDING,
                                  top + row_height / 2 + 4.0, color, ratio)

    def _paint_bars(self, batch: QuadBatch, rect: QRectF, row_height: float, now: float, window_seconds: float,
                    ratio: float) -> None:
        notes = self.notes
        left, right = rect.left() + GUTTER_WIDTH, rect.right()
        start, end = window_bounds(now, window_seconds)
        seconds_to_x = (right - left) / (end - start)
        for position in np.flatnonzero((notes.ends >= start) & (notes.starts <= end)):
            note_start, note_end = float(notes.starts[position]), float(notes.ends[position])
            color = QColor.fromRgba(notes.colors[position])
            is_sounding = note_start <= now < note_end
            color.setAlpha(ALPHA_NOW if is_sounding else (ALPHA_NEXT if note_start > now else ALPHA_PAST))
            label = notes.labels[position]
            label_width = self._labels.entry(label, theme.ON_ACCENT, ratio).logical_width
            top = rect.top() + LANE_PADDING + int(notes.row_indexes[position]) * row_height
            x0 = left + (note_start - start) * seconds_to_x
            x1 = left + (note_end - start) * seconds_to_x
            bar_x, bar_y, bar_width, bar_height = bar_rect(top, row_height, max(x0, left), x1, label_width)
            if bar_x + bar_width < left or bar_x > right:
                continue
            bar_width = min(bar_width, right - bar_x)
            if is_sounding:
                outline = QColor(color).lighter(150)
                batch.add_shapes(np.array([[bar_x - 1.5, bar_y - 1.5, bar_width + 3.0, bar_height + 3.0]]),
                                 premultiplied(outline), radius=BAR_RADIUS + 1.5)
            batch.add_shapes(np.array([[bar_x, bar_y, bar_width, bar_height]]), premultiplied(color),
                             radius=BAR_RADIUS)
            if bar_width >= label_width + 2 * LABEL_PADDING:
                self._labels.add_text(batch, label, bar_x + LABEL_PADDING, bar_y + bar_height / 2 + 4.0,
                                      theme.ON_ACCENT, ratio)


CHIP_LANE_MIN_HEIGHT = 44.0
CHIP_LANE_MAX_HEIGHT = 72.0
CHIP_LANE_FRACTION = 0.22
CHIP_HEIGHT = 22.0
CHIP_PADDING = 6.0
CHIP_FONT_PIXEL_SIZE = 12
TRAIL_THICKNESS = 4.0
CHIP_ALPHA_NOW, CHIP_ALPHA_NEXT, CHIP_ALPHA_PAST = 255, 170, 90
TRAIL_MAX_ALPHA = 70


class ChipLane:
    """Carril de fichas de los visores de vientos (Llaves, Pistones, Vara, Armónica): cada nota es una ficha con su
    rótulo en su inicio y una estela hasta su fin, sobre el centro de su renglón. Cumple la misma interfaz que
    `TimeLane`. Un renglón por línea: 1 en una parte; una sección partida (Trompeta 1, 2...) lleva un renglón por
    línea con su título arriba a la izquierda, alineado con el panel de esa línea."""

    def __init__(self, key: str) -> None:
        font = QFont()
        font.setPixelSize(CHIP_FONT_PIXEL_SIZE)
        font.setBold(True)
        self._labels = TextAtlas(font, f"{key}.lane")
        self.notes = LaneNotes()

    def set_notes(self, notes: LaneNotes) -> None:
        self.notes = notes

    def preferred_height(self, available: float) -> float:
        return min(CHIP_LANE_MAX_HEIGHT, max(CHIP_LANE_MIN_HEIGHT, available * CHIP_LANE_FRACTION))

    def time_at_x(self, x: float, rect: QRectF, now: float, window_seconds: float) -> float:
        start, end = window_bounds(now, window_seconds)
        return start + (x - rect.left()) / max(1.0, rect.width()) * (end - start)

    def paint(self, batch: QuadBatch, renderer: QuadRenderer, rect: QRectF, now: float, window_seconds: float,
              ratio: float) -> None:
        notes = self.notes
        row_count = max(1, len(notes.rows))
        row_height = rect.height() / row_count
        batch.add_rect(rect.left(), rect.top(), rect.width(), rect.height(), theme.SURFACE)
        for row in range(row_count):
            batch.add_rect(rect.left(), rect.top() + row * row_height, rect.width(), SEPARATOR_HEIGHT, theme.BORDER)
        start, end = window_bounds(now, window_seconds)
        seconds_to_x = rect.width() / (end - start)
        for position in np.flatnonzero((notes.ends >= start) & (notes.starts <= end)):
            note_start, note_end = float(notes.starts[position]), float(notes.ends[position])
            center_y = rect.top() + (int(notes.row_indexes[position]) + 0.5) * row_height
            x0 = rect.left() + (note_start - start) * seconds_to_x
            x1 = rect.left() + (note_end - start) * seconds_to_x
            color = QColor.fromRgba(notes.colors[position])
            color.setAlpha(CHIP_ALPHA_NOW if note_start <= now < note_end
                           else (CHIP_ALPHA_NEXT if note_start > now else CHIP_ALPHA_PAST))
            label = notes.labels[position]
            box_width = self._labels.entry(label, theme.ON_ACCENT, ratio).logical_width + 2 * CHIP_PADDING
            # Todo queda dentro del carril: con líneas apiladas, a su izquierda están los paneles. Una nota que empezó
            # antes del borde deja su ficha pegada al borde mientras sigue sonando.
            trail_left, trail_right = max(x0, rect.left()), min(x1, rect.right())
            if x1 > x0 + box_width / 2 and trail_right > trail_left:
                trail = QColor(color)
                trail.setAlpha(min(TRAIL_MAX_ALPHA, color.alpha()))
                batch.add_rect(trail_left, center_y - TRAIL_THICKNESS / 2, trail_right - trail_left, TRAIL_THICKNESS,
                               trail, TRAIL_THICKNESS / 2)
            left = max(x0 - box_width / 2, rect.left())
            if left + box_width > max(x1, x0 + box_width / 2) or left > rect.right():
                continue
            batch.add_shapes(np.array([[left, center_y - CHIP_HEIGHT / 2, box_width, CHIP_HEIGHT]]),
                             premultiplied(color), radius=5.0)
            self._labels.add_text(batch, label, left + CHIP_PADDING, center_y + 4.5, theme.ON_ACCENT, ratio)
        for row, lane_row in enumerate(notes.rows):
            if lane_row.title:
                self._labels.add_text(batch, lane_row.title, rect.left() + 6.0, rect.top() + row * row_height + 14.0,
                                      theme.TEXT_FAINT, ratio)
        playhead_x = rect.left() + (now - start) * seconds_to_x
        batch.add_rect(playhead_x - 1.0, rect.top(), 2.0, rect.height(), theme.DANGER)
        self._labels.register(renderer)
