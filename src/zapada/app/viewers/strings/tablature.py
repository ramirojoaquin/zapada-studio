"""Visor genérico Tablatura (VIS-25): cualquier parte con altura leída en un instrumento de cuerdas con trastes.

Las notas llegan ya puestas en el mástil (`zapada.instruments.tablature`). El dibujo es una escena de la GPU como el
rollo (PERF-06): carriles por cuerda, el cabezal fijo a la misma fracción del ancho que el rollo, cada nota con su
traste y una línea de duración; se dibuja en su widget QRhi y fuera de pantalla con el motor de visores.
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRectF, QSize, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch, RhiCanvas, TextAtlas, premultiplied
from zapada.app.viewers.note_index import NOTE_NAMES
from zapada.app.viewers.piano.piano_roll import window_bounds
from zapada.app.viewers.roll_lane import RollLane, build_roll_lane_notes
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.tablature import TabNotes

DEFAULT_TAB_WINDOW_SECONDS = 6.0
MIN_TAB_WINDOW_SECONDS = 2.0
MAX_TAB_WINDOW_SECONDS = 20.0
TAB_ZOOM_FACTOR = 0.85
LABEL_COLUMN_WIDTH = 34
LANE_MARGIN = 22
NOTE_HEIGHT = 18
NOTE_PADDING = 5
DURATION_THICKNESS = 4


def string_label(midi: int) -> str:
    return NOTE_NAMES[midi % 12]


class TablatureScene(RollLaneScene):
    """Carriles de las cuerdas (la más aguda arriba, como se lee una tablatura) y las notas que pasan por el cabezal.
    No es un widget: usa width(), height(), devicePixelRatioF() y update() de su superficie."""

    def _init_tablature(self, clock: PlaybackClock) -> None:
        self.clock = clock
        self.tab_notes = TabNotes()
        self.tuning: tuple[int, ...] = ()
        self.window_seconds = DEFAULT_TAB_WINDOW_SECONDS
        self.note_color = QColor(theme.ACCENT)
        self.roll_lane = RollLane("tablature")
        self.notes_mode = ""
        font = QFont()
        font.setPixelSize(12)
        font.setBold(True)
        self._frets = TextAtlas(font, "tab.frets")

    def set_tab(self, tab_notes: TabNotes, tuning: tuple[int, ...]) -> None:
        self.tab_notes = tab_notes
        self.tuning = tuning
        self._refresh_roll()
        self.data_changed()

    def _refresh_roll(self) -> None:
        notes = self.tab_notes
        if not len(notes) or not self.tuning:
            pitches = np.zeros(0, dtype=np.int32)
        else:
            pitches = np.asarray(self.tuning, dtype=np.int32)[notes.strings] + notes.frets
        velocities = notes.velocities if len(notes.velocities) == len(notes) else None
        self.roll_lane.set_notes(build_roll_lane_notes(
            notes.starts, notes.ends, pitches, np.zeros(len(notes), dtype=np.int32), (self.note_color,), velocities))

    def roll_rect(self) -> QRectF:
        return QRectF(0.0, 0.0, float(self.width()), float(self.height()))

    def seek_time_at(self, x: float, y: float) -> float | None:
        """El tiempo al que lleva un clic: el del pianoroll en Scroll o Falling; en la tablatura, por x."""
        if not self.notes_mode:
            return self.time_at_x(x) if x >= LABEL_COLUMN_WIDTH else None
        return self.roll_lane.time_at_point(x, y, self.roll_rect(), self.clock.now(), self.window_seconds)

    def set_note_color(self, color: QColor) -> None:
        self.note_color = QColor(color)
        self._refresh_roll()
        self.update()

    def set_window_seconds(self, seconds: float) -> None:
        self.window_seconds = max(MIN_TAB_WINDOW_SECONDS, min(MAX_TAB_WINDOW_SECONDS, seconds))
        self.update()

    def zoom(self, steps: int) -> None:
        """Más pasos, menos segundos en la ventana (más cerca)."""
        self.set_window_seconds(self.window_seconds * (TAB_ZOOM_FACTOR ** steps))

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def plot_rect(self) -> QRectF:
        return QRectF(LABEL_COLUMN_WIDTH, 0.0, max(1.0, self.width() - LABEL_COLUMN_WIDTH), max(1.0, self.height()))

    def lane_y(self, string: int) -> float:
        """Altura del carril de una cuerda (índice de la ficha, 0 la más grave, que va abajo)."""
        count = len(self.tuning)
        top, bottom = LANE_MARGIN, max(LANE_MARGIN + 1.0, self.height() - LANE_MARGIN)
        if count < 2:
            return (top + bottom) / 2
        return bottom - string * (bottom - top) / (count - 1)

    def time_at_x(self, x: float) -> float:
        plot = self.plot_rect()
        start, end = window_bounds(self.clock.now(), self.window_seconds)
        return start + (x - plot.left()) / plot.width() * (end - start)

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        ratio = self.devicePixelRatioF()
        if self.notes_mode:
            self.roll_lane.paint(batch, renderer, self.roll_rect(), self.clock.now(), self.window_seconds, ratio)
            return
        width, height = float(self.width()), float(self.height())
        plot = self.plot_rect()
        now = self.clock.now()
        start, end = window_bounds(now, self.window_seconds)
        seconds_to_x = plot.width() / (end - start)
        for string in range(len(self.tuning)):
            y = self.lane_y(string)
            batch.add_rect(plot.left(), y - 0.5, plot.width(), 1.0, theme.BORDER_STRONG)
        self._add_notes(batch, plot, now, start, end, seconds_to_x, ratio)
        # La columna de los nombres de las cuerdas va encima de las notas: una nota que entra o sale por el borde
        # izquierdo pasa por debajo, como en una ventana, en vez de pisar el nombre ("E12").
        batch.add_rect(0.0, 0.0, LABEL_COLUMN_WIDTH, height, theme.SURFACE)
        for string, midi in enumerate(self.tuning):
            self._frets.add_text(batch, string_label(midi), 12.0, self.lane_y(string) + 4.0, theme.TEXT_MUTED, ratio)
        playhead_x = plot.left() + (now - start) * seconds_to_x
        batch.add_rect(playhead_x - 1.0, 0.0, 2.0, height, theme.DANGER)
        batch.add_rect(0.0, height - 1.0, width, 1.0, theme.GRID_LINE)
        self._frets.register(renderer)

    def _add_notes(self, batch: QuadBatch, plot: QRectF, now: float, start: float, end: float, seconds_to_x: float,
                   ratio: float) -> None:
        notes = self.tab_notes
        if not len(notes) or not self.tuning:
            return
        visible = np.flatnonzero((notes.ends >= start) & (notes.starts <= end))
        sounding_color = QColor(self.note_color)
        waiting_color = QColor(self.note_color)
        waiting_color.setAlpha(150)
        trail_color = QColor(self.note_color)
        trail_color.setAlpha(70)
        for position in visible:
            note_start, note_end = float(notes.starts[position]), float(notes.ends[position])
            x0 = plot.left() + (note_start - start) * seconds_to_x
            x1 = plot.left() + (note_end - start) * seconds_to_x
            y = self.lane_y(int(notes.strings[position]))
            is_sounding = note_start <= now < note_end
            label = str(int(notes.frets[position]))
            entry_width = self._frets.entry(label, theme.ON_ACCENT, ratio).logical_width
            box_width = entry_width + 2 * NOTE_PADDING
            if x1 > x0 + box_width:
                batch.add_rect(x0 + box_width / 2, y - DURATION_THICKNESS / 2, x1 - x0 - box_width / 2,
                               DURATION_THICKNESS, trail_color, DURATION_THICKNESS / 2)
            left = x0 - box_width / 2
            # Una ficha a medias en un borde se leería como otro traste ("2" por "12"): se dibuja solo entera.
            if left < plot.left() or left + box_width > plot.right():
                continue
            batch.add_shapes(np.array([[left, y - NOTE_HEIGHT / 2, box_width, NOTE_HEIGHT]]),
                             premultiplied(sounding_color if is_sounding else waiting_color), radius=4.0)
            self._frets.add_text(batch, label, left + NOTE_PADDING, y + 4.5, theme.ON_ACCENT, ratio)


class TablatureWidget(TablatureScene, RhiCanvas):
    """La tablatura en su widget QRhi: clic o arrastre para buscar, rueda para el zoom del tiempo."""

    seek_requested = Signal(float)

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self._init_tablature(clock)
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(880, 220)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        seconds = self.seek_time_at(event.position().x(), event.position().y())
        if seconds is not None:
            self.seek_requested.emit(max(0.0, seconds))

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120
        if steps:
            self.zoom(steps)


class OffscreenTablature(TablatureScene, OffscreenSurface):
    """La tablatura fuera de pantalla (motor de visores)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_tablature(self.offscreen_clock)
