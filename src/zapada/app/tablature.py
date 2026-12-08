"""Visor genérico Tablatura (VIS-25): cualquier parte con altura leída en un instrumento de cuerdas con trastes.

Cada nota va a una cuerda y un traste elegidos con el algoritmo de digitación de F3 (`instruments.fretted`, Viterbi
con costos de tocabilidad). Antes, la regla de rango (VIS-06) corre de octava la nota que no entra en el instrumento;
cuántas se corrieron lo dice la barra del visor. El acorde que tiene más notas que cuerdas se queda con las más agudas.

La pieza se corta en tramos independientes (en los silencios o cada `MAX_SEGMENT_EVENTS` eventos) para que el
Viterbi, cuadrático en estados por evento, quede lineal en la cantidad de notas.

El dibujo es una escena de la GPU como el rollo (PERF-06): carriles por cuerda, el cabezal fijo a la misma fracción
del ancho que el rollo, cada nota con su traste y una línea de duración; se dibuja en su widget QRhi y fuera de
pantalla con el motor de visores.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QRectF, QSize, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app import theme
from zapada.app.clock import PlaybackClock
from zapada.app.gpu import QuadBatch, RhiCanvas, TextAtlas, premultiplied
from zapada.app.keyboard import NOTE_NAMES
from zapada.app.piano_roll import window_bounds
from zapada.app.roll_lane import RollLane, build_roll_lane_notes
from zapada.app.viewer_engine import OffscreenSurface
from zapada.instruments.fretted import assign_frets, candidate_positions, prefer_zone
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range

DEFAULT_TABLATURE_INSTRUMENT = "guitar"
ONSET_TOLERANCE_SECONDS = 0.03
SEGMENT_GAP_SECONDS = 0.5
MAX_SEGMENT_EVENTS = 48
# En un acorde de más de 3 notas, cada nota prueba solo sus 3 posiciones de traste más bajo (6 notas con 6
# posiciones cada una serían 46656 combinaciones por evento).
MAX_CHORD_CANDIDATES = 3
CROWDED_CHORD_NOTES = 3
DEFAULT_TAB_WINDOW_SECONDS = 6.0
MIN_TAB_WINDOW_SECONDS = 2.0
MAX_TAB_WINDOW_SECONDS = 20.0
TAB_ZOOM_FACTOR = 0.85
LABEL_COLUMN_WIDTH = 34
LANE_MARGIN = 22
NOTE_HEIGHT = 18
NOTE_PADDING = 5
DURATION_THICKNESS = 4


@dataclass(frozen=True)
class TabNotes:
    """Las notas ya puestas en el mástil, ordenadas por inicio. `strings` es el índice de la cuerda en la afinación
    de la ficha (0 la más grave); `octaves`, cuántas octavas se corrió cada nota para entrar (VIS-06). `dropped`
    cuenta las notas que no entran en ninguna octava o que sobran en un acorde."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    strings: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    frets: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    octaves: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    dropped: int = 0
    velocities: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))

    def __len__(self) -> int:
        return len(self.starts)

    @property
    def shifted_count(self) -> int:
        return int(np.count_nonzero(self.octaves))

    def octave_shift(self) -> int:
        return most_common_shift(self.octaves)


def most_common_shift(octaves: np.ndarray) -> int:
    """La corrida más común entre las notas corridas (positiva es hacia arriba), 0 si ninguna se corrió."""
    moved = octaves[octaves != 0]
    if not len(moved):
        return 0
    values, counts = np.unique(moved, return_counts=True)
    return int(values[np.argmax(counts)])


def group_events(starts: np.ndarray, pitches: np.ndarray) -> list[np.ndarray]:
    """Posiciones de las notas agrupadas por ataque (las que empiezan a menos de ONSET_TOLERANCE_SECONDS juntas)."""
    events: list[list[int]] = []
    event_start = -np.inf
    for position in np.argsort(starts, kind="stable"):
        if starts[position] - event_start > ONSET_TOLERANCE_SECONDS:
            events.append([])
            event_start = starts[position]
        events[-1].append(int(position))
    return [np.array(sorted(event, key=lambda position: pitches[position])) for event in events]


def split_segments(events: list[np.ndarray], starts: np.ndarray, ends: np.ndarray) -> list[list[np.ndarray]]:
    segments: list[list[np.ndarray]] = []
    latest_end = -np.inf
    for event in events:
        onset = float(starts[event[0]])
        if not segments or onset - latest_end > SEGMENT_GAP_SECONDS or len(segments[-1]) >= MAX_SEGMENT_EVENTS:
            segments.append([])
        segments[-1].append(event)
        latest_end = max(latest_end, float(ends[event].max()))
    return segments


@dataclass(frozen=True)
class Neck:
    """El mástil con el que se arma la tablatura: afinación, último traste, cejilla y zona preferida (Posición)."""

    tuning: tuple[int, ...]
    frets: int
    capo: int = 0
    zone: tuple[int, int] | None = None


def _playable_event(pitches: list[int], neck: Neck) -> list[int]:
    """Las notas del evento que se pueden tocar juntas: sin repetidas y, si hay más que cuerdas, las más agudas."""
    unique = sorted(set(pitches))
    unique = [pitch for pitch in unique if candidate_positions(pitch, neck.tuning, neck.frets, neck.capo)]
    return unique[-len(neck.tuning):]


def _assign_segment(groups: list[list[int]], neck: Neck):
    """Viterbi del tramo, o None si algún acorde no tiene una asignación sin cuerdas repetidas."""
    try:
        return assign_frets(groups, neck.tuning, neck.frets, neck.capo, neck.zone)
    except ValueError:
        return None


def _greedy_positions(pitches: list[int], neck: Neck) -> list[tuple[int, int] | None]:
    """Respaldo para acordes apretados: de la más aguda a la más grave, cada nota en su traste más bajo de una
    cuerda que quede libre (None si no queda ninguna)."""
    used: set[int] = set()
    chosen: list[tuple[int, int] | None] = []
    for pitch in sorted(pitches, reverse=True):
        options = sorted(prefer_zone(candidate_positions(pitch, neck.tuning, neck.frets, neck.capo), neck.zone),
                         key=lambda position: position.fret)
        option = next((position for position in options if position.string not in used), None)
        if option is not None:
            used.add(option.string)
            chosen.append((option.string, option.fret))
        else:
            chosen.append(None)
    return chosen[::-1]


def instrument_neck(instrument: Instrument, tuning: tuple[int, ...] | None = None, capo: int = 0,
                    zone: tuple[int, int] | None = None) -> Neck:
    """El mástil de una ficha. Una sin trastes (el bajo fretless, `frets` 0) se toca hasta donde llega su rango."""
    tuning = tuning or instrument.strings
    frets = instrument.frets or 0
    if not frets and tuning and instrument.range_high is not None:
        frets = max(0, instrument.range_high - max(tuning))
    return Neck(tuple(tuning), frets, min(capo, frets), zone)


def build_tab_notes(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, instrument: Instrument,
                    transpose: int = 0, neck: Neck | None = None,
                    velocities: np.ndarray | None = None) -> TabNotes:
    """Pone en el mástil del instrumento las notas de una parte (altura real, más la transposición que se ve). Sin
    `neck`, el de la ficha con su primera afinación y sin cejilla. `velocities` (0, desconocida) viaja con cada nota."""
    neck = neck or instrument_neck(instrument)
    tuning = neck.tuning
    if not tuning or not len(starts):
        return TabNotes(dropped=len(starts))
    # Abajo manda el mástil (la afinación elegida y la cejilla); arriba, el rango de la ficha.
    low = min(tuning) + neck.capo
    high = max(low, instrument.range_high)
    shown = np.asarray(pitches, dtype=np.int32) + transpose
    fitted = np.empty_like(shown)
    octaves = np.zeros(len(shown), dtype=np.int16)
    is_fitting = np.ones(len(shown), dtype=bool)
    for position, pitch in enumerate(shown):
        fit = fit_to_range(int(pitch), low, high)
        fitted[position] = fit.midi
        octaves[position] = fit.octaves
        is_fitting[position] = fit.adjustment != RangeAdjustment.NO_FIT
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    kept = np.flatnonzero(is_fitting)
    placed_positions: list[int] = []
    placed_strings: list[int] = []
    placed_frets: list[int] = []
    events = group_events(starts[kept], fitted[kept])
    for segment in split_segments([kept[event] for event in events], starts, ends):
        groups = [_playable_event([int(fitted[position]) for position in event], neck) for event in segment]
        if any(len(group) > CROWDED_CHORD_NOTES for group in groups):
            assigned = None
        else:
            assigned = _assign_segment(groups, neck) if all(groups) else None
        for event, group, event_index in zip(segment, groups, range(len(segment)), strict=False):
            if assigned is not None:
                positions = {note.midi: (note.position.string, note.position.fret) for note in assigned[event_index]}
            else:
                positions = {pitch: place for pitch, place in zip(group, _greedy_positions(group, neck), strict=False)
                             if place is not None}
            taken: set[int] = set()
            for position in event:
                pitch = int(fitted[position])
                if pitch in positions and pitch not in taken:
                    taken.add(pitch)
                    string, fret = positions[pitch]
                    placed_positions.append(int(position))
                    placed_strings.append(string)
                    placed_frets.append(fret)
    order = np.argsort(starts[placed_positions], kind="stable") if placed_positions else np.zeros(0, dtype=int)
    selected = np.asarray(placed_positions, dtype=int)[order]
    strengths = np.zeros(len(shown), dtype=np.int16) if velocities is None else np.asarray(velocities, dtype=np.int16)
    return TabNotes(starts[selected], ends[selected], np.asarray(placed_strings, dtype=np.int16)[order],
                    np.asarray(placed_frets, dtype=np.int16)[order], octaves[selected],
                    len(shown) - len(selected), strengths[selected])


def string_label(midi: int) -> str:
    return NOTE_NAMES[midi % 12]


class TablatureScene:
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
        self.update()

    def set_notes_mode(self, mode: str) -> None:
        """"" es la tablatura; Scroll o Falling, el pianoroll de los demás visores (VIS-28)."""
        self.notes_mode = mode
        if mode:
            self.roll_lane.set_mode(mode)
        self.update()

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
        batch.add_rect(0.0, height - 1.0, width, 1.0, QColor(255, 255, 255, 34))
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
