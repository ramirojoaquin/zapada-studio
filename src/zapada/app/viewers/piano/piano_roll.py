"""Piano roll horizontal sincronizado con el reproductor: teclado de 88 teclas, notas, espectrograma y zoom."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QFont,
    QFontMetricsF,
    QImage,
    QMouseEvent,
    QPainter,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch, RhiCanvas, TextAtlas, clip_rects, new_layer, premultiplied, snap_rects
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, NoteIndex, VisibleNotes
from zapada.app.viewers.piano.finger_labels import (
    DIGIT_WIDTH,
    FINGER_COLOR,
    FINGER_FONT_PIXELS,
    MIN_LABELED_NOTE_HEIGHT,
    MIN_LABELED_NOTE_WIDTH,
    finger_font,
    fingers_at,
)
from zapada.app.viewers.piano.hand_editing import HandEditor
from zapada.app.viewers.piano.note_selection import (
    BAND_BORDER_ALPHA,
    BAND_FILL_ALPHA,
    HALO_ALPHA,
    PointerGesture,
    halo_rects,
    lighten,
    rect_at_point,
    rects_in_box,
)
from zapada.app.viewers.piano.spectrogram import SpectrogramTiles
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.keyboard_geometry import HIGHEST_PITCH, KEY_COUNT, LOWEST_PITCH, is_black_key
from zapada.works.view_state import DEFAULT_NOTES_VISIBLE, DEFAULT_SPECTROGRAM_OPACITY_PERCENT

# Ancho de la columna del teclado: cabe entero el nombre de una fuente ("Separated piano", "Piano separado") a 10 px.
KEYBOARD_WIDTH = 90
SOURCE_LABEL_MARGIN = 4.0
HEADER_HEIGHT = 18
PLAYHEAD_FRACTION = 0.22
MIN_WINDOW_SECONDS = 1.5
MAX_WINDOW_SECONDS = 60.0
DEFAULT_WINDOW_SECONDS = 8.0
UNKNOWN_VELOCITY_ALPHA = 215
MIN_ALPHA = 70
MAX_ALPHA = 255
ZOOM_FACTOR = 1.2
ROLL_MINIMUM_HEIGHT = 120
DASH_LENGTH = 4.0
DASH_GAP = 2.0


@dataclass
class RollLayer:
    """Una fuente de notas dibujada con su color."""

    name: str
    index: NoteIndex
    color: QColor
    is_hand_colored: bool = False


def source_label(names: str, metrics: QFontMetricsF) -> str:
    """El nombre de las fuentes que cabe en la columna del teclado; solo se recorta si varias fuentes no entran."""
    return metrics.elidedText(names, Qt.TextElideMode.ElideRight, int(KEYBOARD_WIDTH - 2 * SOURCE_LABEL_MARGIN))


def window_bounds(now: float, window_seconds: float) -> tuple[float, float]:
    """Intervalo de tiempo visible con el cabezal fijo a PLAYHEAD_FRACTION del ancho."""
    start = now - window_seconds * PLAYHEAD_FRACTION
    return start, start + window_seconds


def format_time(seconds: float) -> str:
    total = max(0, int(seconds))
    return f"{total // 60}:{total % 60:02d}"


def vertical_line(x: float, plot: QRectF, width: float = 1.0) -> tuple[float, float, float, float]:
    """Línea vertical de `width` px centrada en x, como el lápiz de QPainter (con su extremo cuadrado)."""
    return (x - width / 2, plot.top() - width / 2, width, plot.height() + width)


def dashed_line(x: float, plot: QRectF) -> list[tuple[float, float, float, float]]:
    """Trazos de Qt.DashLine de 1 px: 4 px de trazo y 2 de hueco, cada trazo con su extremo cuadrado."""
    dashes = []
    y = plot.top()
    while y < plot.bottom():
        dashes.append((x - 0.5, y - 0.5, 1.0, min(DASH_LENGTH, plot.bottom() - y) + 1.0))
        y += DASH_LENGTH + DASH_GAP
    return dashes


def velocity_alpha(velocities: np.ndarray) -> np.ndarray:
    """Opacidad (0 a 1) de cada nota según su velocidad MIDI (1 a 127); la desconocida (0) lleva opacidad fija."""
    velocity = velocities.astype(np.float64)
    return np.where(velocity <= 0, UNKNOWN_VELOCITY_ALPHA,
                    (MIN_ALPHA + (MAX_ALPHA - MIN_ALPHA) * np.minimum(velocity, 127) / 127).astype(np.int64)) / 255.0


def build_roll_notes(visible: VisibleNotes, hands: np.ndarray | None, layer_color: QColor, plot: QRectF,
                     window_start: float, seconds_to_x: float, row_height: float,
                     transpose: int = 0, top_pitch: int = HIGHEST_PITCH,
                     pitch_count: int = KEY_COUNT) -> tuple[np.ndarray, np.ndarray]:
    """Rectángulos y colores premultiplicados de las notas visibles de una capa (sin bucles de Python).

    El color es el de la mano si se conoce (derecha ámbar, izquierda celeste) y si no el de la capa; la opacidad
    sale de la velocidad MIDI (1 a 127), y la desconocida (0, fuente de video) va con opacidad fija. `transpose`
    sube las filas esa cantidad de semitonos; las que salen de las 88 teclas quedan fuera del área y se recortan.
    `top_pitch` y `pitch_count` acotan el eje de alturas (por omisión las 88 teclas): el rollo de un visor de
    instrumento muestra solo el rango de la parte."""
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


class PianoRollScene(RollLaneScene):
    """Rollo horizontal sin widget: se dibuja en su widget QRhi o fuera de pantalla (motor de visores). Usa
    width(), height(), devicePixelRatioF() y update() de la superficie que lo dibuja."""

    def _init_piano_roll(self, clock: PlaybackClock) -> None:
        self.clock = clock
        self._layers_key: tuple | None = None
        self._rows_image = self._keyboard_image_cache = QImage()
        self._keyboard_key: tuple | None = None
        self.layers: list[RollLayer] = []
        self.transpose_semitones = 0
        # roll_lane importa de este módulo (el cabezal, las ventanas): se carga aquí para no cerrar el ciclo.
        from zapada.app.viewers.roll_lane import RollLane
        self.roll_lane = RollLane("roll")
        self.notes_mode = ""
        self.window_seconds = DEFAULT_WINDOW_SECONDS
        self.spectrogram: SpectrogramTiles | None = None
        self.is_spectrogram_visible = False
        self.is_notes_visible = DEFAULT_NOTES_VISIBLE
        self.spectrogram_opacity = DEFAULT_SPECTROGRAM_OPACITY_PERCENT / 100
        self._spectrogram_keys: set[str] = set()
        self.marker_times: list[float] = []
        self.loop_range: tuple[float, float] | None = None
        self._editor: HandEditor | None = None
        self._band: QRectF | None = None
        self._label_font = QFont()
        self._label_font.setPixelSize(10)
        self._labels = TextAtlas(self._label_font, "roll.labels")
        self.is_fingering_visible = False
        self._finger_labels = TextAtlas(finger_font(), "roll.fingers")

    def set_editor(self, editor: HandEditor) -> None:
        """Con editor, las notas de la primera fuente se pueden elegir con el mouse."""
        self._editor = editor
        editor.selection_changed.connect(self.update)
        editor.hands_changed.connect(self.update)

    def _editable_layer(self) -> RollLayer | None:
        editor = self._editor
        if editor is None or editor.index is None:
            return None
        return next((layer for layer in self.layers if layer.is_hand_colored and layer.index is editor.index), None)

    def _note_rects(self, layer: RollLayer) -> tuple[np.ndarray, np.ndarray]:
        """Posiciones y rectángulos (en píxeles del widget) de las notas visibles de la capa."""
        plot = self.plot_rect()
        start, end = window_bounds(self.clock.now(), self.window_seconds)
        positions = layer.index.visible_positions(start, end)
        rects, _colors = build_roll_notes(layer.index.take(positions), None, layer.color, plot, start,
                                          plot.width() / (end - start), plot.height() / KEY_COUNT, self.transpose_semitones)
        return positions, rects

    def note_at(self, point: QPointF) -> int | None:
        """Posición en el índice de la nota bajo el punto, o None."""
        layer = self._editable_layer()
        if layer is None or not self.is_notes_visible:
            return None
        positions, rects = self._note_rects(layer)
        found = rect_at_point(rects, point.x(), point.y())
        return None if found is None else int(positions[found])

    def notes_in(self, box: QRectF) -> np.ndarray:
        layer = self._editable_layer()
        if layer is None or not self.is_notes_visible:
            return np.zeros(0, dtype=np.int64)
        positions, rects = self._note_rects(layer)
        return positions[rects_in_box(rects, box)]

    def set_transpose(self, semitones: int) -> None:
        """Muestra notas, teclas encendidas y espectrograma `semitones` semitonos más arriba (o abajo), como suena;
        los índices de notas no se tocan."""
        self.transpose_semitones = semitones
        self.roll_lane.set_transpose(semitones)
        self.update()

    def set_layers(self, layers: list[RollLayer]) -> None:
        self.layers = layers
        self._refresh_roll_lane()
        self.update()

    def _refresh_roll_lane(self) -> None:
        from zapada.app.viewers.roll_lane import build_roll_lane_notes
        indexes = [layer.index for layer in self.layers]
        lines = [np.full(len(index), number, dtype=np.int32) for number, index in enumerate(indexes)]
        join = lambda arrays, dtype: np.concatenate(arrays) if arrays else np.zeros(0, dtype=dtype)
        self.roll_lane.set_notes(build_roll_lane_notes(
            join([index.starts for index in indexes], np.float64), join([index.ends for index in indexes], np.float64),
            join([index.pitches for index in indexes], np.int16), join(lines, np.int32),
            tuple(layer.color for layer in self.layers), join([index.velocities for index in indexes], np.int16)))

    def roll_rect(self) -> QRectF:
        return QRectF(0.0, 0.0, float(self.width()), float(self.height()))

    def seek_time_at(self, x: float, y: float) -> float | None:
        """El tiempo al que lleva un clic en Scroll o Falling; None si cae donde no se busca."""
        return self.roll_lane.time_at_point(x, y, self.roll_rect(), self.clock.now(), self.window_seconds)

    def set_spectrogram(self, tiles: SpectrogramTiles | None) -> None:
        if self.spectrogram is not None:
            self.spectrogram.cancel()
            self.spectrogram.tile_loaded.disconnect(self._on_tile_loaded)
        self.spectrogram = tiles
        if tiles is not None:
            tiles.tile_loaded.connect(self._on_tile_loaded)
        self.update()

    def _on_tile_loaded(self, _index: int) -> None:
        if self.is_spectrogram_visible:
            self.update()

    def set_spectrogram_visible(self, is_visible: bool) -> None:
        self.is_spectrogram_visible = is_visible
        self.update()

    def set_fingering_visible(self, is_visible: bool) -> None:
        """Muestra el dedo sugerido al comienzo de cada nota (COMP-10)."""
        self.is_fingering_visible = is_visible
        self.update()

    def set_notes_visible(self, is_visible: bool) -> None:
        """Oculta o muestra las notas del rollo sin tocar las capas elegidas ni el teclado de la izquierda."""
        self.is_notes_visible = is_visible
        self.update()

    def set_markers(self, times: list[float]) -> None:
        self.marker_times = times
        self.update()

    def set_loop_range(self, loop_range: tuple[float, float] | None) -> None:
        self.loop_range = loop_range
        self.update()

    def set_window_seconds(self, seconds: float) -> None:
        self.window_seconds = max(MIN_WINDOW_SECONDS, min(MAX_WINDOW_SECONDS, seconds))
        self.update()

    def zoom(self, steps: int) -> None:
        self.set_window_seconds(self.window_seconds * (ZOOM_FACTOR ** -steps))

    def plot_rect(self) -> QRectF:
        return QRectF(KEYBOARD_WIDTH, HEADER_HEIGHT, max(1, self.width() - KEYBOARD_WIDTH),
                      max(1, self.height() - HEADER_HEIGHT))

    def time_at_x(self, x: float) -> float:
        plot = self.plot_rect()
        start, end = window_bounds(self.clock.now(), self.window_seconds)
        return start + (x - plot.left()) / plot.width() * (end - start)

    def _row_top(self, pitch: int, plot: QRectF) -> float:
        return plot.top() + (HIGHEST_PITCH - pitch) * plot.height() / KEY_COUNT

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def _static_layers(self, renderer) -> None:
        """Fondo con las filas: se pinta con QPainter solo cuando cambia el tamaño."""
        key = (self.width(), self.height(), self.devicePixelRatioF(), theme.revision())
        if self._layers_key != key:
            plot = self.plot_rect()
            row_height = plot.height() / KEY_COUNT
            self._rows_image = new_layer(self.width(), self.height(), self.devicePixelRatioF())
            painter = QPainter(self._rows_image)
            painter.fillRect(QRectF(0, 0, self.width(), self.height()), theme.BACKGROUND)
            self._paint_rows(painter, plot, row_height)
            painter.end()
            self._layers_key = key
        renderer.set_image("roll.rows", self._rows_image, key)

    def _paint_rows(self, painter: QPainter, plot: QRectF, row_height: float) -> None:
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            color = theme.ROLL_BLACK_ROW if is_black_key(pitch) else theme.ROLL_WHITE_ROW
            painter.fillRect(QRectF(plot.left(), self._row_top(pitch, plot), plot.width(), row_height), color)
            if pitch % 12 == 0:
                painter.setPen(QPen(theme.ROLL_OCTAVE_LINE, 1))
                y = self._row_top(pitch, plot) + row_height
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

    def _keyboard_image(self, renderer, plot: QRectF, row_height: float, now: float) -> None:
        """Teclado de la izquierda: chico, se repinta con QPainter (mismo orden que antes: cada fila tapa el
        rótulo de la de abajo) solo cuando cambia qué suena."""
        sounding = tuple(frozenset(pitch + self.transpose_semitones for pitch in layer.index.sounding_pitches(now))
                         for layer in self.layers)
        colors = tuple(layer.color.rgba() for layer in self.layers)
        key = (self.height(), self.devicePixelRatioF(), sounding, colors, theme.revision())
        if self._keyboard_key != key:
            self._keyboard_image_cache = new_layer(KEYBOARD_WIDTH + 1, self.height(), self.devicePixelRatioF())
            painter = QPainter(self._keyboard_image_cache)
            painter.setClipRect(QRectF(0, plot.top(), KEYBOARD_WIDTH + 1, plot.height()))
            painter.setFont(self._label_font)
            for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
                top = self._row_top(pitch, plot)
                is_black = is_black_key(pitch)
                key_width = KEYBOARD_WIDTH * (0.62 if is_black else 1.0)
                painter.fillRect(QRectF(0, top, KEYBOARD_WIDTH, row_height), theme.KEY_WHITE_SHADE)
                painter.fillRect(QRectF(0, top, key_width, row_height), theme.KEY_BLACK if is_black else theme.KEY_WHITE)
                active = [layer.color for layer, pitches in zip(self.layers, sounding, strict=False) if pitch in pitches]
                for position, color in enumerate(active):
                    share = row_height / len(active)
                    painter.fillRect(QRectF(0, top + position * share, KEYBOARD_WIDTH, share), color)
                if pitch % 12 == 0:
                    painter.setPen(theme.KEY_LABEL)
                    painter.drawText(QPointF(KEYBOARD_WIDTH - 22, top + row_height - 1), f"C{pitch // 12 - 1}")
            painter.setPen(QPen(theme.KEY_LABEL, 1))
            painter.drawLine(QPointF(KEYBOARD_WIDTH, plot.top()), QPointF(KEYBOARD_WIDTH, plot.bottom()))
            painter.end()
            self._keyboard_key = key
        renderer.set_image("roll.keyboard", self._keyboard_image_cache, key)

    def _add_snapped(self, batch: QuadBatch, rects, colors, clip: QRectF) -> None:
        """Rectángulos con bordes nítidos (sin antialiasing, como pintaba QPainter) recortados a `clip`."""
        rects = np.asarray(rects, dtype=np.float64).reshape(-1, 4)
        if not len(rects):
            return
        snapped = snap_rects(rects, self.devicePixelRatioF())
        clipped, _uvs, keep = clip_rects(snapped, None, clip)
        if not len(clipped):
            return
        colors = np.asarray(colors, dtype=np.float32)
        batch.add_shapes(clipped, colors if colors.ndim == 1 else colors[keep])

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        now = self.clock.now()
        if self.notes_mode:
            self.roll_lane.paint(batch, renderer, self.roll_rect(), now, self.window_seconds, self.devicePixelRatioF())
            return
        plot = self.plot_rect()
        start, end = window_bounds(now, self.window_seconds)
        seconds_to_x = plot.width() / (end - start)
        row_height = plot.height() / KEY_COUNT
        width, height = float(self.width()), float(self.height())
        self._static_layers(renderer)
        batch.add_image("roll.rows", 0.0, 0.0, width, height)
        self._add_spectrogram(batch, renderer, plot, start, end)
        self._add_grid_and_ranges(batch, plot, start, end, seconds_to_x)
        if self.is_notes_visible:
            for layer in self.layers:
                self._add_notes(batch, renderer, layer, plot, start, end, seconds_to_x, row_height)
        self._add_band(batch, plot)
        self._add_header(batch, renderer, plot, start, end, seconds_to_x)
        self._keyboard_image(renderer, plot, row_height, now)
        batch.add_image("roll.keyboard", 0.0, 0.0, KEYBOARD_WIDTH + 1, height)
        playhead_x = plot.left() + (now - start) * seconds_to_x
        self._add_snapped(batch, [(playhead_x - 1, plot.top() - 1, 2, plot.height() + 2)], premultiplied(theme.DANGER),
                          QRectF(0, 0, width, height))

    def _add_spectrogram(self, batch: QuadBatch, renderer, plot: QRectF, start: float, end: float) -> None:
        """Solo quedan en la GPU las teselas que se dibujan en este cuadro; las demás se liberan."""
        drawn: set[str] = set()
        if self.is_spectrogram_visible and self.spectrogram is not None:
            for placement in self.spectrogram.placements(plot, start, end, self.transpose_semitones):
                image = self.spectrogram.tile_image(placement.index)
                if image is None:
                    continue
                key = f"roll.cqt.{placement.index}"
                drawn.add(key)
                renderer.set_image(key, image, image.cacheKey())
                rects, uvs, _keep = clip_rects(np.array([placement.target]), np.array([placement.uv]), plot)
                batch.add_images(key, rects, uvs, self.spectrogram_opacity)
        for key in self._spectrogram_keys - drawn:
            renderer.discard_image(key)
        self._spectrogram_keys = drawn

    def _add_grid_and_ranges(self, batch: QuadBatch, plot: QRectF, start: float, end: float,
                             seconds_to_x: float) -> None:
        if self.loop_range is not None:
            loop_start, loop_end = self.loop_range
            x0 = plot.left() + (loop_start - start) * seconds_to_x
            x1 = plot.left() + (loop_end - start) * seconds_to_x
            self._add_snapped(batch, [(x0, plot.top(), x1 - x0, plot.height())], premultiplied(theme.LOOP_FILL), plot)
            self._add_snapped(batch, [vertical_line(x0, plot), vertical_line(x1, plot)], premultiplied(theme.ACCENT),
                              plot)
        step = 1.0 if self.window_seconds <= 15 else (5.0 if self.window_seconds <= 40 else 10.0)
        first = int(start // step) * step
        seconds = first + step * np.arange(int((end - first) // step) + 1)
        xs = plot.left() + (seconds - start) * seconds_to_x
        self._add_snapped(batch, [vertical_line(x, plot) for x in xs.tolist()], premultiplied(theme.ROLL_GRID), plot)
        dashes = [rect for marker_time in self.marker_times if start <= marker_time <= end
                  for rect in dashed_line(plot.left() + (marker_time - start) * seconds_to_x, plot)]
        self._add_snapped(batch, dashes, premultiplied(theme.ACCENT_WARM), plot)

    def _add_notes(self, batch: QuadBatch, renderer, layer: RollLayer, plot: QRectF, start: float, end: float,
                   seconds_to_x: float, row_height: float) -> None:
        positions = layer.index.visible_positions(start, end)
        if len(positions) == 0:
            return
        visible = layer.index.take(positions)
        hands = visible.hands if layer.is_hand_colored else None
        rects, colors = build_roll_notes(visible, hands, layer.color, plot, start, seconds_to_x, row_height,
                                         self.transpose_semitones)
        editor = self._editor
        if editor is not None and layer.is_hand_colored and layer.index is editor.index and editor.has_selection():
            selected = editor.mask[positions]
            if selected.any():
                self._add_snapped(batch, halo_rects(rects[selected]), np.full(4, HALO_ALPHA, dtype=np.float32), plot)
                colors[selected] = lighten(colors[selected])
        self._add_snapped(batch, rects, colors, plot)
        if layer.is_hand_colored:
            self._add_fingers(batch, renderer, layer, positions, rects, plot)

    def _add_fingers(self, batch: QuadBatch, renderer, layer: RollLayer, positions: np.ndarray, rects: np.ndarray,
                     plot: QRectF) -> None:
        """El dedo sugerido al comienzo de cada nota que cabe entera en el área de las notas."""
        if not self.is_fingering_visible:
            return
        fingers = fingers_at(layer.index, positions)
        if fingers is None:
            return
        ratio = self.devicePixelRatioF()
        labeled = 0
        for (x, y, width, note_height), finger in zip(rects.tolist(), fingers.tolist(), strict=True):
            if finger == 0 or width < MIN_LABELED_NOTE_WIDTH or note_height < MIN_LABELED_NOTE_HEIGHT or x < plot.left() \
                    or x + width > plot.right() or y < plot.top() or y + note_height > plot.bottom():
                continue
            self._finger_labels.add_text(batch, str(finger), x + (width - DIGIT_WIDTH) / 2,
                                         y + (note_height + FINGER_FONT_PIXELS * 0.7) / 2, FINGER_COLOR, ratio)
            labeled += 1
        if labeled:
            self._finger_labels.register(renderer)

    def _add_band(self, batch: QuadBatch, plot: QRectF) -> None:
        """El rectángulo de selección mientras se arrastra."""
        band = self._band
        if band is None:
            return
        self._add_snapped(batch, [(band.x(), band.y(), band.width(), band.height())],
                          np.full(4, BAND_FILL_ALPHA, dtype=np.float32), plot)
        border = np.full(4, BAND_BORDER_ALPHA, dtype=np.float32)
        edges = [(band.x(), band.y(), band.width(), 1.0), (band.x(), band.bottom() - 1, band.width(), 1.0),
                 (band.x(), band.y(), 1.0, band.height()), (band.right() - 1, band.y(), 1.0, band.height())]
        self._add_snapped(batch, edges, border, plot)

    def _add_header(self, batch: QuadBatch, renderer, plot: QRectF, start: float, end: float,
                    seconds_to_x: float) -> None:
        ratio = self.devicePixelRatioF()
        batch.add_rect(0.0, 0.0, float(self.width()), HEADER_HEIGHT, theme.SURFACE)
        step = 1.0 if self.window_seconds <= 15 else (5.0 if self.window_seconds <= 40 else 10.0)
        label_step = 2.0 if step == 1.0 and self.window_seconds > 8 else step
        second = int(start // label_step) * label_step
        while second <= end:
            x = plot.left() + (second - start) * seconds_to_x
            # Un tiempo cuya línea ya pasó el borde del teclado no se rotula: su etiqueta quedaría cortada al lado del
            # nombre de la fuente ("piano-stem 36") y se leería como el primer tiempo.
            if second >= 0 and x >= plot.left():
                self._labels.add_text(batch, format_time(second), x + 3, HEADER_HEIGHT - 5, theme.TEXT_MUTED, ratio)
            second += label_step
        # Las fuentes van sobre la columna del teclado, donde no hay etiquetas de tiempo.
        names = " + ".join(layer.name for layer in self.layers)
        if names:
            batch.add_rect(0.0, 0.0, KEYBOARD_WIDTH, HEADER_HEIGHT, theme.SURFACE)
            metrics = QFontMetricsF(self._label_font)
            elided = source_label(names, metrics)
            baseline = (HEADER_HEIGHT - metrics.height()) / 2 + metrics.ascent()
            self._labels.add_text(batch, elided, SOURCE_LABEL_MARGIN, baseline, theme.TEXT, ratio)
        self._labels.register(renderer)


class OffscreenPianoRoll(PianoRollScene, OffscreenSurface):
    """El rollo fuera de pantalla (motor de visores), con su propio reloj detenido en el tiempo de cada cuadro."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_piano_roll(self.offscreen_clock)


class PianoRollWidget(PianoRollScene, RhiCanvas):
    """El rollo en su widget QRhi: clic y arrastre para buscar, selección de notas, zoom con la rueda."""

    seek_requested = Signal(float)
    window_changed = Signal(float)
    context_menu_requested = Signal(QPoint)

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self._init_piano_roll(clock)
        self._gesture = PointerGesture()
        # El mismo mínimo que la cascada y los demás visores: con el escenario dividido y el panel de trabajos abierto
        # la ventana de 1000 px de alto no tiene que crecer.
        self.setMinimumHeight(ROLL_MINIMUM_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_window_seconds(self, seconds: float) -> None:
        super().set_window_seconds(seconds)
        self.window_changed.emit(self.window_seconds)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.notes_mode:
            seconds = self.seek_time_at(event.position().x(), event.position().y())
            if seconds is not None:
                self.seek_requested.emit(max(0.0, seconds))
            return
        if event.position().x() < KEYBOARD_WIDTH:
            return
        position = event.position()
        if self._editable_layer() is None:
            self.seek_requested.emit(max(0.0, self.time_at_x(position.x())))
            return
        self._gesture.begin(position, event.modifiers(), self.note_at(position))
        if self._gesture.hit is None and not self._gesture.has_modifier():
            self.seek_requested.emit(max(0.0, self.time_at_x(position.x())))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not event.buttons() & Qt.MouseButton.LeftButton or self.notes_mode:
            return
        position = event.position()
        kind = self._gesture.move(position)
        if kind == "box":
            self._band = self._gesture.box(position)
            self.update()
        elif (kind in ("scrub", "idle")) and position.x() >= KEYBOARD_WIDTH:
            self.seek_requested.emit(max(0.0, self.time_at_x(position.x())))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        gesture, editor = self._gesture, self._editor
        if event.button() != Qt.MouseButton.LeftButton or editor is None:
            return
        if gesture.kind == "box":
            editor.select(self.notes_in(gesture.box(event.position())), gesture.selection_mode())
        elif gesture.kind == "click":
            if gesture.hit is not None:
                editor.select([gesture.hit], gesture.selection_mode())
            elif not gesture.has_modifier():
                editor.clear()
        self._band = None
        gesture.reset()
        self.update()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """Clic derecho sobre una nota: si no estaba elegida pasa a ser la selección, y se ofrece el menú de manos."""
        editor = self._editor
        if editor is None:
            return
        hit = self.note_at(QPointF(event.pos()))
        if hit is not None and not editor.mask[hit]:
            editor.select([hit], "replace")
        if editor.has_selection():
            self.context_menu_requested.emit(event.globalPos())

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta:
            self.zoom(1 if delta > 0 else -1)
            event.accept()
