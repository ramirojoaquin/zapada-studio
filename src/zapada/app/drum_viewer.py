"""Visor de batería (VIS-16): los golpes de una parte sin altura (las notas GM que escribe `transcribe-track` para la
batería, docs/formats.md) en carriles por pieza o en el pentagrama de percusión.

- **Carriles**, de arriba abajo: crash, ride, hi-hat, toms, caja y bombo (`DRUM_LANES`). La intensidad del golpe es
  el tamaño y la opacidad; un golpe suave (ghost note, velocidad menor a `GHOST_VELOCITY`) va hueco; los toms llevan
  su número (1 es el más agudo de los que tiene la parte) y el hi-hat abierto, un círculo arriba.
- **Pentagrama**: 5 líneas con cada pieza en su `staff_position` (`percussion_pieces.toml`), cabeza en cruz para
  los platillos y redonda para el resto, y el mismo círculo del hi-hat abierto.
- **Regla "1 y 2 y"** arriba: los tiempos y sus corcheas entre los compases (`count_marks`), de los compases marcados
  a mano o del mapa de tempo de la obra, con 4 tiempos por compás.
- **Kit** (`drum_kit.py`): el dibujo de la batería a la izquierda de los carriles o del pentagrama, con cada pieza
  encendida cuando suena; se puede ocultar (opción `kit`).
- **Mostrar piezas**: los carriles ocultos no se dibujan en ninguno de los dos modos.
- **Falling** (opción Notas, VIS-28): cada pieza es una columna y sus golpes caen hacia el kit, que queda abajo, en
  vez de pasar de derecha a izquierda; el modo Scroll es lo de arriba.

Es una escena de la GPU como la tablatura (PERF-06): un batch por cuadro, en su widget QRhi y fuera de pantalla con
el motor de visores (F10).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QCoreApplication, QRectF
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter
from PySide6.QtWidgets import QWidget

from zapada.app import theme
from zapada.app.clock import PlaybackClock
from zapada.app.drum_kit import KIT_HEIGHT, KIT_WIDTH, kit_key, kit_state, paint_kit
from zapada.app.gpu import QuadBatch, TextAtlas, new_layer, premultiplied
from zapada.app.piano_roll import PLAYHEAD_FRACTION
from zapada.app.roll_lane import FALLING
from zapada.app.scrolling_scene import ScrollingCanvas, ScrollingScene
from zapada.app.viewer_engine import OffscreenSurface
from zapada.instruments.percussion import LANES, piece_for_gm_note
import itertools

# De arriba abajo, como se leen en una partitura de batería (los platillos arriba, el bombo abajo).
DRUM_LANES = ("crash", "ride", "hihat", "toms", "snare", "kick")
CYMBAL_LANES = frozenset({"crash", "ride", "hihat"})
DRUM_LAYOUT_LANES = "lanes"
DRUM_LAYOUT_STAFF = "staff"
HIHAT_OPEN_PIECE = "hihat_open"
GHOST_VELOCITY = 45
MAX_VELOCITY = 127
MIN_HIT_SCALE = 0.45
MIN_HIT_ALPHA = 0.35
# Un golpe se ve encendido este tiempo después de sonar.
STRIKE_SECONDS = 0.12
BEATS_PER_MEASURE = 4
# Las corcheas ("y") se escriben solo si entran con esta separación en píxeles.
MIN_EIGHTH_SPACING = 18.0
DEFAULT_DRUM_WINDOW_SECONDS = 4.0
LABEL_COLUMN_WIDTH = 84
# El kit va a la izquierda de los rótulos con la proporción de su dibujo, sin pasar de esta fracción del ancho.
KIT_MIN_WIDTH = 120.0
KIT_MAX_SHARE = 0.4
KIT_IMAGE_KEY = "drums.kit"
RULER_HEIGHT = 22
LANE_MARGIN = 6
HIT_FILL = 0.66
GHOST_RING = 2.0
STAFF_STEPS = 16  # del paso -3 al 12: las piezas van de -2 (pedal del hi-hat) a 11 (crash)
STAFF_LOWEST_STEP = -3
MAX_STAFF_STEP = 12.0
STAFF_HEAD_STEPS = 1.7
LEDGER_STEPS = 3.2
STAFF_LINE_THICKNESS = 1.0
BEAT_LINE = QColor(255, 255, 255, 22)
MEASURE_LINE = QColor(255, 255, 255, 60)
LANE_STRIPE = QColor(255, 255, 255, 8)
# Falling: el kit abajo con esta parte del alto (entre un mínimo y un máximo), la franja de rótulos sobre él y los
# golpes con este ancho máximo.
FALLING_KIT_SHARE = 0.38
FALLING_KIT_MIN_HEIGHT = 110.0
FALLING_KIT_MAX_HEIGHT = 220.0
FALLING_LABEL_STRIP = 22.0
FALLING_HIT_WIDTH = 64.0
FALLING_HIT_FILL = 0.7


def lane_label(lane: str) -> str:
    labels = {
        "crash": lambda: QCoreApplication.translate("DrumViewer", "Crash"),
        "ride": lambda: QCoreApplication.translate("DrumViewer", "Ride"),
        "hihat": lambda: QCoreApplication.translate("DrumViewer", "Hi-hat"),
        "toms": lambda: QCoreApplication.translate("DrumViewer", "Toms"),
        "snare": lambda: QCoreApplication.translate("DrumViewer", "Snare"),
        "kick": lambda: QCoreApplication.translate("DrumViewer", "Kick"),
    }
    return labels[lane]()


def and_label() -> str:
    """La corchea entre dos tiempos al contar "1 y 2 y"."""
    return QCoreApplication.translate("DrumViewer", "&", "the off-beat eighth when counting 1 & 2 &")


@dataclass(frozen=True)
class DrumHits:
    """Los golpes de una parte, ordenados por inicio. `lanes` es el índice en `DRUM_LANES`; `tom_numbers`, el número
    del tom (1 el más agudo de la parte, 0 si no es tom). `unknown` cuenta las notas que no son de ninguna pieza."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    velocities: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    lanes: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    staff_positions: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    tom_numbers: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    is_open: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    unknown: int = 0

    def __len__(self) -> int:
        return len(self.starts)

    def lane_counts(self) -> dict[str, int]:
        counts = np.bincount(self.lanes, minlength=len(DRUM_LANES)) if len(self) else np.zeros(len(DRUM_LANES))
        return {lane: int(count) for lane, count in zip(DRUM_LANES, counts, strict=False)}


def build_drum_hits(starts: np.ndarray, pitches: np.ndarray, velocities: np.ndarray) -> DrumHits:
    """Pone cada nota GM en su pieza. Los toms se numeran por altura de su nota GM entre los que tiene la parte."""
    starts = np.asarray(starts, dtype=np.float64)
    pitches = np.asarray(pitches, dtype=np.int32)
    velocities = np.asarray(velocities, dtype=np.int32)
    pieces = [piece_for_gm_note(int(pitch)) for pitch in pitches]
    kept = np.array([piece is not None for piece in pieces], dtype=bool)
    tom_notes = sorted({int(pitch) for pitch, piece in zip(pitches, pieces, strict=False) if piece is not None and piece.lane == "toms"},
                       reverse=True)
    tom_number = {note: number for number, note in enumerate(tom_notes, start=1)}
    order = np.argsort(starts[kept], kind="stable")
    chosen = [piece for piece in pieces if piece is not None]
    chosen = [chosen[position] for position in order]
    chosen_pitches = pitches[kept][order]
    return DrumHits(
        starts=starts[kept][order],
        velocities=velocities[kept][order].astype(np.int16),
        lanes=np.array([DRUM_LANES.index(piece.lane) for piece in chosen], dtype=np.int8),
        staff_positions=np.array([piece.staff_position for piece in chosen], dtype=np.int8),
        tom_numbers=np.array([tom_number.get(int(pitch), 0) if piece.lane == "toms" else 0
                              for piece, pitch in zip(chosen, chosen_pitches, strict=False)], dtype=np.int8),
        is_open=np.array([piece.id == HIHAT_OPEN_PIECE for piece in chosen], dtype=bool),
        unknown=int(np.count_nonzero(~kept)),
    )


def velocity_share(velocities: np.ndarray) -> np.ndarray:
    """La intensidad de 0 a 1; una velocidad desconocida (0) cuenta como media."""
    values = np.asarray(velocities, dtype=np.float64)
    values = np.where(values <= 0, MAX_VELOCITY / 2, values)
    return np.clip(values / MAX_VELOCITY, 0.0, 1.0)


def hit_scale(velocities: np.ndarray) -> np.ndarray:
    return MIN_HIT_SCALE + (1.0 - MIN_HIT_SCALE) * velocity_share(velocities)


def hit_alpha(velocities: np.ndarray) -> np.ndarray:
    return MIN_HIT_ALPHA + (1.0 - MIN_HIT_ALPHA) * velocity_share(velocities)


def is_ghost(velocities: np.ndarray) -> np.ndarray:
    values = np.asarray(velocities)
    return (values > 0) & (values < GHOST_VELOCITY)


@dataclass(frozen=True)
class CountMark:
    """Una marca de la regla: su tiempo, su rótulo ("1".."4" o la corchea) y si es el primer tiempo del compás."""

    time: float
    beat: int  # 1 a BEATS_PER_MEASURE; 0 es la corchea entre tiempos
    is_downbeat: bool


def count_marks(measure_times: np.ndarray, start: float, end: float,
                beats_per_measure: int = BEATS_PER_MEASURE) -> list[CountMark]:
    """Tiempos y corcheas entre `start` y `end`: cada compás se reparte en tiempos iguales y cada tiempo en 2
    corcheas. Después del último compás sigue con el largo del último; antes del primero no hay regla."""
    times = np.asarray(measure_times, dtype=np.float64)
    if len(times) < 2:
        return []
    last_length = float(times[-1] - times[-2])
    if last_length <= 0:
        return []
    marks: list[CountMark] = []
    first = max(0, int(np.searchsorted(times, start, side="right")) - 1)
    measure = first
    while True:
        measure_start = float(times[measure]) if measure < len(times) else float(times[-1]) + (
            measure - len(times) + 1) * last_length
        if measure_start > end:
            break
        measure_end = float(times[measure + 1]) if measure + 1 < len(times) else measure_start + last_length
        eighth = (measure_end - measure_start) / (2 * beats_per_measure)
        for step in range(2 * beats_per_measure):
            time = measure_start + step * eighth
            if start <= time <= end:
                beat = step // 2 + 1 if step % 2 == 0 else 0
                marks.append(CountMark(time, beat, step == 0))
        measure += 1
    return marks


class DrumScene(ScrollingScene):
    """Carriles o pentagrama de batería con los golpes que pasan por el cabezal. No es un widget."""

    min_window_seconds = 1.5
    max_window_seconds = 16.0

    def _init_drums(self, clock: PlaybackClock) -> None:
        self._init_scrolling(clock, DEFAULT_DRUM_WINDOW_SECONDS)
        self.hits = DrumHits()
        self.measure_times = np.zeros(0)
        self.layout_name = DRUM_LAYOUT_LANES
        self.hidden_lanes: frozenset[str] = frozenset()
        self.note_color = QColor(theme.VIOLET)
        self.is_kit_visible = True
        self.notes_mode = ""
        self._kit_image = None
        self._kit_key: tuple | None = None
        label_font = QFont()
        label_font.setPixelSize(12)
        self._labels = TextAtlas(label_font, "drums.labels")
        number_font = QFont()
        number_font.setPixelSize(11)
        number_font.setBold(True)
        self._numbers = TextAtlas(number_font, "drums.numbers")

    def set_hits(self, hits: DrumHits) -> None:
        self.hits = hits
        self.update()

    def set_measure_times(self, measure_times: np.ndarray) -> None:
        self.measure_times = np.asarray(measure_times, dtype=np.float64)
        self.update()

    def set_layout(self, layout: str) -> None:
        self.layout_name = layout if layout in (DRUM_LAYOUT_LANES, DRUM_LAYOUT_STAFF) else DRUM_LAYOUT_LANES
        self.update()

    def set_hidden_lanes(self, lanes) -> None:
        self.hidden_lanes = frozenset(lane for lane in lanes if lane in LANES)
        self.update()

    def set_note_color(self, color: QColor) -> None:
        self.note_color = QColor(color)
        self.update()

    def set_kit_visible(self, is_visible: bool) -> None:
        self.is_kit_visible = is_visible
        self.update()

    def set_notes_mode(self, mode: str) -> None:
        """Cómo pasan o caen los golpes: "" y Scroll son los carriles o el pentagrama; Falling, columnas hacia el kit."""
        self.notes_mode = mode
        self.update()

    def is_falling(self) -> bool:
        return self.notes_mode == FALLING

    def lookahead(self) -> float:
        """Segundos de golpes que se ven caer: lo que en Scroll queda a la derecha del cabezal."""
        return self.window_seconds * (1.0 - PLAYHEAD_FRACTION)

    def falling_kit_height(self) -> float:
        """El alto del kit de abajo en Falling (0 si está oculto)."""
        if not self.is_kit_visible:
            return 0.0
        return min(self.height() * 0.5, max(FALLING_KIT_MIN_HEIGHT, min(FALLING_KIT_MAX_HEIGHT,
                                                                         self.height() * FALLING_KIT_SHARE)))

    def hit_line_y(self) -> float:
        """Donde los golpes llegan al kit en Falling: sobre la franja de rótulos."""
        return max(1.0, self.height() - self.falling_kit_height() - FALLING_LABEL_STRIP)

    def column_rect(self, lane: str) -> QRectF | None:
        """La columna de una pieza en Falling (None si está oculta)."""
        shown = self.shown_lanes()
        if lane not in shown:
            return None
        width = self.width() / len(shown)
        return QRectF(shown.index(lane) * width, 0.0, width, self.hit_line_y())

    def time_at_point(self, x: float, y: float) -> float | None:
        """El tiempo al que lleva un clic: por x en Scroll; en Falling, por y sobre la línea de llegada (más arriba,
        más adelante). None si el clic no cae donde se busca."""
        if not self.is_falling():
            return self.time_at_x(x) if x >= self.label_column_width else None
        line_y = self.hit_line_y()
        if y > line_y:
            return None
        return self.clock.now() + (line_y - y) / line_y * self.lookahead()

    def kit_width(self) -> float:
        """El ancho del dibujo de la batería a la izquierda (0 si está oculto): la proporción de su dibujo según el
        alto, entre un mínimo y una fracción del ancho."""
        if not self.is_kit_visible:
            return 0.0
        return max(1.0, min(max(KIT_MIN_WIDTH, self.height() * KIT_WIDTH / KIT_HEIGHT),
                            self.width() * KIT_MAX_SHARE))

    @property
    def label_column_width(self) -> float:
        """Del borde izquierdo al primer carril: el kit y la columna de rótulos."""
        return self.kit_width() + LABEL_COLUMN_WIDTH

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def shown_lanes(self) -> tuple[str, ...]:
        return tuple(lane for lane in DRUM_LANES if lane not in self.hidden_lanes)

    def lane_rect(self, lane: str) -> QRectF | None:
        """El carril de una pieza en el modo carriles (None si está oculta)."""
        shown = self.shown_lanes()
        if lane not in shown:
            return None
        top = RULER_HEIGHT + LANE_MARGIN
        height = max(1.0, (self.height() - top - LANE_MARGIN) / len(shown))
        return QRectF(0.0, top + shown.index(lane) * height, float(self.width()), height)

    def staff_geometry(self) -> tuple[float, float]:
        """La altura de la línea inferior del pentagrama y la distancia entre un paso y el siguiente: el pentagrama
        con todas sus piezas, centrado en el alto y con pasos de hasta `MAX_STAFF_STEP` píxeles."""
        top = RULER_HEIGHT + LANE_MARGIN
        available = max(1.0, self.height() - top - LANE_MARGIN)
        step = min(MAX_STAFF_STEP, available / STAFF_STEPS)
        lowest = top + (available + STAFF_STEPS * step) / 2 - step / 2
        return lowest + STAFF_LOWEST_STEP * step, step

    def staff_y(self, position: int) -> float:
        bottom_line, step = self.staff_geometry()
        return bottom_line - position * step

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        ratio = self.devicePixelRatioF()
        if self.is_falling():
            self._paint_falling(batch, renderer, ratio)
            return
        width, height = float(self.width()), float(self.height())
        plot = self.plot_rect()
        now = self.clock.now()
        start, end = self.visible_window()
        seconds_to_x = plot.width() / (end - start)
        self._prepare_texts(ratio)
        if self.layout_name == DRUM_LAYOUT_STAFF:
            self._add_staff(batch, plot)
        else:
            self._add_lanes(batch, plot)
        self._add_ruler(batch, plot, start, end, seconds_to_x, ratio)
        self._add_hits(batch, plot, now, start, end, seconds_to_x, ratio)
        playhead_x = plot.left() + (now - start) * seconds_to_x
        batch.add_rect(playhead_x - 1.0, 0.0, 2.0, height, theme.DANGER)
        # El kit y la columna de rótulos van encima: los golpes que ya pasaron se esconden debajo.
        batch.add_rect(0.0, 0.0, plot.left(), height, theme.SURFACE)
        self._add_kit(batch, renderer, now, ratio)
        if self.layout_name == DRUM_LAYOUT_STAFF:
            self._add_staff_labels(batch, ratio)
        else:
            self._add_lane_labels(batch, ratio)
        batch.add_rect(0.0, height - 1.0, width, 1.0, QColor(255, 255, 255, 34))
        for atlas in (self._labels, self._numbers):
            atlas.register(renderer)

    def _add_kit(self, batch: QuadBatch, renderer, now: float, ratio: float,
                 area: QRectF | None = None) -> None:
        """El dibujo de la batería con las piezas encendidas en `now`, a la izquierda o, con `area`, en ese lugar. Se
        pinta en una imagen que solo se rehace cuando cambia algo (el encendido cuantizado, las piezas ocultas, el
        color o el tamaño)."""
        if not self.is_kit_visible:
            return
        width = self.kit_width() if area is None else area.width()
        height = float(self.height()) if area is None else area.height()
        hits = self.hits
        tom_count = int(hits.tom_numbers.max(initial=0))
        state = kit_state(hits.starts, hits.velocities, hits.lanes, hits.tom_numbers, hits.is_open, now, DRUM_LANES)
        key = kit_key(state, tom_count, self.hidden_lanes, self.note_color, width, height, ratio)
        if key != self._kit_key:
            image = new_layer(width, height, ratio)
            painter = QPainter(image)
            paint_kit(painter, width, height, state, tom_count, self.hidden_lanes, self.note_color)
            painter.end()
            self._kit_image, self._kit_key = image, key
        renderer.set_image(KIT_IMAGE_KEY, self._kit_image, self._kit_key)
        if area is not None:
            batch.add_image(KIT_IMAGE_KEY, area.left(), area.top(), width, height)
            return
        batch.add_image(KIT_IMAGE_KEY, 0.0, 0.0, width, height)
        batch.add_rect(width - 0.5, 0.0, 1.0, height, theme.BORDER)

    def _paint_falling(self, batch: QuadBatch, renderer, ratio: float) -> None:
        """Columnas por pieza con los golpes cayendo hacia el kit de abajo (VIS-28)."""
        width, height = float(self.width()), float(self.height())
        now = self.clock.now()
        line_y = self.hit_line_y()
        self._prepare_texts(ratio)
        shown = self.shown_lanes()
        for index, lane in enumerate(shown):
            rect = self.column_rect(lane)
            if index % 2 == 0:
                batch.add_rect(rect.left(), 0.0, rect.width(), line_y, LANE_STRIPE)
            batch.add_rect(rect.right() - 0.5, 0.0, 1.0, line_y, theme.BORDER)
        self._add_falling_beats(batch, now, line_y)
        self._add_falling_hits(batch, now, line_y, ratio)
        batch.add_rect(0.0, line_y - 1.0, width, 2.0, theme.DANGER)
        batch.add_rect(0.0, line_y + 1.0, width, height - line_y - 1.0, theme.SURFACE)
        for lane in shown:
            rect = self.column_rect(lane)
            label = lane_label(lane)
            label_width = self._labels.entry(label, theme.TEXT_MUTED, ratio).logical_width
            self._labels.add_text(batch, label, rect.center().x() - label_width / 2,
                                  line_y + FALLING_LABEL_STRIP - 6.0, theme.TEXT_MUTED, ratio)
        kit_height = self.falling_kit_height()
        if kit_height:
            kit_width = min(width, kit_height * KIT_WIDTH / KIT_HEIGHT)
            self._add_kit(batch, renderer, now, ratio,
                          QRectF((width - kit_width) / 2, height - kit_height, kit_width, kit_height))
        for atlas in (self._labels, self._numbers):
            atlas.register(renderer)

    def _add_falling_beats(self, batch: QuadBatch, now: float, line_y: float) -> None:
        """Los tiempos del compás como líneas que caen con los golpes."""
        lookahead = self.lookahead()
        for mark in count_marks(self.measure_times, now, now + lookahead):
            if mark.beat:
                y = line_y - (mark.time - now) / lookahead * line_y
                batch.add_rect(0.0, y - 0.5, float(self.width()), 1.0, MEASURE_LINE if mark.is_downbeat else BEAT_LINE)

    def _add_falling_hits(self, batch: QuadBatch, now: float, line_y: float, ratio: float) -> None:
        hits = self.hits
        shown = self.shown_lanes()
        if not len(hits) or not shown:
            return
        lookahead = self.lookahead()
        first = int(np.searchsorted(hits.starts, now - STRIKE_SECONDS, side="left"))
        last = int(np.searchsorted(hits.starts, now + lookahead, side="right"))
        scales = hit_scale(hits.velocities[first:last])
        alphas = hit_alpha(hits.velocities[first:last])
        ghosts = is_ghost(hits.velocities[first:last])
        column_width = self.width() / len(shown)
        full_width = min(FALLING_HIT_WIDTH, column_width * FALLING_HIT_FILL)
        for offset, position in enumerate(range(first, last)):
            lane = DRUM_LANES[int(hits.lanes[position])]
            rect = self.column_rect(lane)
            if rect is None:
                continue
            hit_start = float(hits.starts[position])
            size = max(8.0, full_width * float(scales[offset]))
            thickness = max(6.0, min(size * 0.3, 14.0))
            center_y = line_y - (hit_start - now) / lookahead * line_y
            color = QColor(self.note_color)
            is_struck = hit_start <= now < hit_start + STRIKE_SECONDS
            color.setAlphaF(1.0 if is_struck else float(alphas[offset]))
            x = rect.center().x()
            if bool(ghosts[offset]):
                self._add_ring(batch, x, center_y, size * 0.8, color, size * 0.2)
            else:
                batch.add_shapes(np.array([[x - size / 2, center_y - thickness / 2, size, thickness]]),
                                 premultiplied(color), radius=min(6.0, thickness / 3))
                number = int(hits.tom_numbers[position])
                if number and thickness >= 14.0:
                    label = str(number)
                    label_width = self._numbers.entry(label, theme.ON_ACCENT, ratio).logical_width
                    self._numbers.add_text(batch, label, x - label_width / 2, center_y + 4.0, theme.ON_ACCENT, ratio)
            if bool(hits.is_open[position]):
                marker = max(6.0, thickness * 0.6)
                self._add_ring(batch, x + size / 2 + marker / 2 + 2.0, center_y, marker, color, max(1.5, marker / 4))

    def _prepare_texts(self, ratio: float) -> None:
        """Pasa al atlas todos los textos que puede usar el cuadro antes de dibujar: si el atlas crece a mitad del
        cuadro, los textos ya puestos quedarían con coordenadas viejas."""
        for lane in DRUM_LANES:
            self._labels.entry(lane_label(lane), theme.TEXT_MUTED, ratio)
        self._labels.entry(QCoreApplication.translate("DrumViewer", "Drums"), theme.TEXT_MUTED, ratio)
        self._labels.entry(and_label(), theme.TEXT_FAINT, ratio)
        for beat in range(1, BEATS_PER_MEASURE + 1):
            for color in (theme.TEXT, theme.TEXT_MUTED):
                self._labels.entry(str(beat), color, ratio)
        for number in range(1, int(self.hits.tom_numbers.max(initial=0)) + 1):
            self._numbers.entry(str(number), theme.ON_ACCENT, ratio)

    def _add_lanes(self, batch: QuadBatch, plot: QRectF) -> None:
        for index, lane in enumerate(self.shown_lanes()):
            rect = self.lane_rect(lane)
            if index % 2 == 0:
                batch.add_rect(plot.left(), rect.top(), plot.width(), rect.height(), LANE_STRIPE)
            batch.add_rect(plot.left(), rect.bottom() - 0.5, plot.width(), 1.0, theme.BORDER)

    def _add_lane_labels(self, batch: QuadBatch, ratio: float) -> None:
        for lane in self.shown_lanes():
            rect = self.lane_rect(lane)
            self._labels.add_text(batch, lane_label(lane), self.kit_width() + theme.SPACE_3, rect.center().y() + 4.0,
                                  theme.TEXT_MUTED, ratio)

    def _add_staff(self, batch: QuadBatch, plot: QRectF) -> None:
        bottom_line, step = self.staff_geometry()
        for line in range(5):
            y = bottom_line - 2 * line * step
            batch.add_rect(plot.left(), y - STAFF_LINE_THICKNESS / 2, plot.width(), STAFF_LINE_THICKNESS,
                           theme.TEXT_FAINT)

    def _add_staff_labels(self, batch: QuadBatch, ratio: float) -> None:
        bottom_line, step = self.staff_geometry()
        # Clave de percusión: 2 barras gruesas sobre las 3 líneas del medio.
        clef_top, clef_bottom = bottom_line - 6 * step, bottom_line - 2 * step
        for offset in (0.0, 7.0):
            batch.add_rect(self.plot_rect().left() - 26.0 + offset, clef_top, 4.0, clef_bottom - clef_top, theme.TEXT_MUTED)
        self._labels.add_text(batch, QCoreApplication.translate("DrumViewer", "Drums"),
                              self.kit_width() + theme.SPACE_3, bottom_line - 4 * step + 4.0, theme.TEXT_MUTED, ratio)

    def _add_ruler(self, batch: QuadBatch, plot: QRectF, start: float, end: float, seconds_to_x: float,
                   ratio: float) -> None:
        batch.add_rect(plot.left(), 0.0, plot.width(), RULER_HEIGHT, theme.SURFACE)
        marks = count_marks(self.measure_times, start, end)
        if not marks:
            return
        eighth_spacing = min((b.time - a.time for a, b in itertools.pairwise(marks)), default=1.0) * seconds_to_x
        and_text = and_label()
        for mark in marks:
            x = plot.left() + (mark.time - start) * seconds_to_x
            if mark.beat:
                batch.add_rect(x - 0.5, RULER_HEIGHT, 1.0, self.height() - RULER_HEIGHT,
                               MEASURE_LINE if mark.is_downbeat else BEAT_LINE)
                color = theme.TEXT if mark.is_downbeat else theme.TEXT_MUTED
                self._labels.add_text(batch, str(mark.beat), x + 3.0, RULER_HEIGHT - 6.0, color, ratio)
            elif eighth_spacing >= MIN_EIGHTH_SPACING:
                self._labels.add_text(batch, and_text, x + 3.0, RULER_HEIGHT - 6.0, theme.TEXT_FAINT, ratio)
        batch.add_rect(plot.left(), RULER_HEIGHT - 1.0, plot.width(), 1.0, theme.BORDER)

    def _hit_center_y(self, lane: int, staff_position: int) -> float | None:
        if self.layout_name == DRUM_LAYOUT_STAFF:
            return self.staff_y(staff_position)
        rect = self.lane_rect(DRUM_LANES[lane])
        return None if rect is None else rect.center().y()

    def _hit_size(self) -> float:
        if self.layout_name == DRUM_LAYOUT_STAFF:
            return STAFF_HEAD_STEPS * self.staff_geometry()[1]
        shown = self.shown_lanes()
        rect = self.lane_rect(shown[0]) if shown else None
        return 0.0 if rect is None else rect.height() * HIT_FILL

    def _add_hits(self, batch: QuadBatch, plot: QRectF, now: float, start: float, end: float, seconds_to_x: float,
                  ratio: float) -> None:
        hits = self.hits
        if not len(hits) or not self.shown_lanes():
            return
        full_size = self._hit_size()
        margin_seconds = full_size / seconds_to_x
        first = int(np.searchsorted(hits.starts, start - margin_seconds, side="left"))
        last = int(np.searchsorted(hits.starts, end + margin_seconds, side="right"))
        scales = hit_scale(hits.velocities[first:last])
        alphas = hit_alpha(hits.velocities[first:last])
        ghosts = is_ghost(hits.velocities[first:last])
        is_staff = self.layout_name == DRUM_LAYOUT_STAFF
        for offset, position in enumerate(range(first, last)):
            lane = int(hits.lanes[position])
            if DRUM_LANES[lane] in self.hidden_lanes:
                continue
            center_y = self._hit_center_y(lane, int(hits.staff_positions[position]))
            hit_start = float(hits.starts[position])
            x = plot.left() + (hit_start - start) * seconds_to_x
            size = max(6.0, full_size * (1.0 if is_staff else float(scales[offset])))
            color = QColor(self.note_color)
            is_struck = hit_start <= now < hit_start + STRIKE_SECONDS
            color.setAlphaF(1.0 if is_struck else float(alphas[offset]))
            is_cymbal = DRUM_LANES[lane] in CYMBAL_LANES
            if is_staff:
                self._add_ledger_lines(batch, x, int(hits.staff_positions[position]))
            if is_staff and is_cymbal:
                self._add_cross(batch, x, center_y, size, color)
            elif bool(ghosts[offset]):
                self._add_ring(batch, x, center_y, size * 0.8, color, size * 0.2)
            else:
                width = size * (1.25 if is_staff else 1.0)
                batch.add_shapes(np.array([[x - width / 2, center_y - size / 2, width, size]]), premultiplied(color),
                                 radius=size / 2 if is_staff else min(6.0, size / 3))
                number = int(hits.tom_numbers[position])
                if number and not is_staff and size >= 14.0:
                    label = str(number)
                    label_width = self._numbers.entry(label, theme.ON_ACCENT, ratio).logical_width
                    self._numbers.add_text(batch, label, x - label_width / 2, center_y + 4.0, theme.ON_ACCENT, ratio)
            if bool(hits.is_open[position]):
                marker = max(6.0, size * 0.45)
                self._add_ring(batch, x, center_y - size / 2 - marker / 2 - 2.0, marker, color, max(1.5, marker / 4))
            if is_struck:
                batch.add_rect(x - 1.0, center_y - size / 2 - 3.0, 2.0, size + 6.0, theme.PLAYHEAD)

    def _add_ledger_lines(self, batch: QuadBatch, x: float, position: int) -> None:
        """Las líneas adicionales de una pieza fuera del pentagrama (de 0 a 8 están las 5 líneas)."""
        step = self.staff_geometry()[1]
        width = LEDGER_STEPS * step
        ledgers = range(10, position + 1, 2) if position > 8 else range(-2, position - 1, -2)
        for ledger in ledgers:
            batch.add_rect(x - width / 2, self.staff_y(ledger) - STAFF_LINE_THICKNESS / 2, width,
                           STAFF_LINE_THICKNESS, theme.TEXT_FAINT)

    @staticmethod
    def _add_ring(batch: QuadBatch, x: float, y: float, size: float, color: QColor, thickness: float) -> None:
        """Un círculo hueco: el anillo del color y el centro del fondo."""
        inner = max(1.0, size - 2 * max(GHOST_RING, thickness))
        batch.add_shapes(np.array([[x - size / 2, y - size / 2, size, size]]), premultiplied(color), radius=size / 2)
        batch.add_shapes(np.array([[x - inner / 2, y - inner / 2, inner, inner]]), premultiplied(theme.BACKGROUND),
                         radius=inner / 2)

    @staticmethod
    def _add_cross(batch: QuadBatch, x: float, y: float, size: float, color: QColor) -> None:
        """La cabeza en cruz de un platillo: cuadraditos sobre las 2 diagonales (un batch no gira rectángulos)."""
        dots = 7
        dot = max(2.0, size / 5)
        offsets = np.linspace(-size / 2 + dot / 2, size / 2 - dot / 2, dots)
        rects = np.array([[x + offset - dot / 2, y + sign * offset - dot / 2, dot, dot]
                          for sign in (1.0, -1.0) for offset in offsets])
        batch.add_shapes(rects, premultiplied(color), radius=dot / 3)


class DrumWidget(DrumScene, ScrollingCanvas):
    """La batería en su widget QRhi."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        ScrollingCanvas.__init__(self, parent)
        self._init_drums(clock)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        seconds = self.time_at_point(event.position().x(), event.position().y())
        if seconds is not None:
            self.seek_requested.emit(max(0.0, seconds))


class OffscreenDrums(DrumScene, OffscreenSurface):
    """La batería fuera de pantalla (motor de visores)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_drums(self.offscreen_clock)
