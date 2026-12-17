"""Horizontal piano roll synchronized with the player: 88 key keyboard, notes, spectrogram and zoom."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QFontMetricsF, QImage, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.ui import theme
from zapada.app.ui.display_format import format_clock
from zapada.app.ui.gpu import (
    ImageSink,
    QuadBatch,
    RhiCanvas,
    TextAtlas,
    clip_rects,
    new_layer,
    outline_rects,
    premultiplied,
    snap_rects,
)
from zapada.app.viewers.glide_lines import add_glide_lines, glide_rects
from zapada.app.viewers.note_index import BLACK_KEY_SHARE, NoteIndex, pitch_name
from zapada.app.viewers.piano.finger_labels import (
    DIGIT_WIDTH,
    FINGER_COLOR,
    FINGER_FONT_PIXELS,
    MIN_LABELED_NOTE_HEIGHT,
    MIN_LABELED_NOTE_WIDTH,
    finger_font,
    fingers_at,
)
from zapada.app.viewers.piano.hand_editing import NoteEditingScene, finish_gesture, select_for_context_menu
from zapada.app.viewers.piano.note_selection import (
    GESTURE_BOX,
    GESTURE_IDLE,
    GESTURE_SCRUB,
    HALO_ALPHA,
    PointerGesture,
    halo_rects,
    lighten,
    rect_at_point,
    rects_in_box,
)
from zapada.app.viewers.piano.spectrogram import SpectrogramTiles
from zapada.app.viewers.roll_lane import RollLane, build_roll_lane_notes, build_roll_notes
from zapada.app.viewers.scrolling_scene import ScrollingScene, wheel_steps
from zapada.app.viewers.time_window import window_bounds
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.keyboard_geometry import HIGHEST_PITCH, KEY_COUNT, LOWEST_PITCH, is_black_key
from zapada.transcription.glides import join_glide_paths
from zapada.works.view_state import DEFAULT_NOTES_VISIBLE, DEFAULT_SPECTROGRAM_OPACITY_PERCENT

# Width of the keyboard column: the whole name of a source ("Separated piano", "Lead guitar") fits at 10 px.
KEYBOARD_WIDTH = 90
SOURCE_LABEL_MARGIN = 4.0
LABEL_FONT_SIZE = 10  # pixels: the time labels of the header and the source names over the keyboard
HEADER_HEIGHT = 18
DEFAULT_WINDOW_SECONDS = 8.0
ROLL_MINIMUM_HEIGHT = 40
DASH_LENGTH = 4.0
DASH_GAP = 2.0


@dataclass
class RollLayer:
    """A note source drawn with its color."""

    name: str
    index: NoteIndex
    color: QColor
    is_hand_colored: bool = False


def source_label(names: str, metrics: QFontMetricsF) -> str:
    """The names of the sources that fit in the keyboard column; it only clips if several sources do not fit."""
    return metrics.elidedText(names, Qt.TextElideMode.ElideRight, int(KEYBOARD_WIDTH - 2 * SOURCE_LABEL_MARGIN))


def vertical_line(x: float, plot: QRectF, width: float = 1.0) -> tuple[float, float, float, float]:
    """Vertical line `width` px wide centered on x, like the QPainter pen (with its square cap)."""
    return (x - width / 2, plot.top() - width / 2, width, plot.height() + width)


def dashed_line(x: float, plot: QRectF) -> list[tuple[float, float, float, float]]:
    """1 px Qt.DashLine dashes: 4 px of dash and 2 of gap, each dash with its square cap."""
    dashes = []
    y = plot.top()
    while y < plot.bottom():
        dashes.append((x - 0.5, y - 0.5, 1.0, min(DASH_LENGTH, plot.bottom() - y) + 1.0))
        y += DASH_LENGTH + DASH_GAP
    return dashes


class PianoRollScene(ScrollingScene, RollLaneScene, NoteEditingScene):
    """Horizontal roll without a widget: drawn in its QRhi widget or offscreen (viewer engine). It uses width(),
    height(), devicePixelRatioF() and update() of the surface drawing it."""

    label_column_width = KEYBOARD_WIDTH
    min_window_seconds = 1.5
    max_window_seconds = 60.0

    def _init_piano_roll(self, clock: PlaybackClock) -> None:
        self._init_scrolling(clock, DEFAULT_WINDOW_SECONDS)
        self._layers_key: tuple | None = None
        self._rows_image = self._keyboard_image_cache = QImage()
        self._keyboard_key: tuple | None = None
        self.layers: list[RollLayer] = []
        self.transpose_semitones = 0
        self.roll_lane = RollLane("roll")
        self.notes_mode = ""
        self.spectrogram: SpectrogramTiles | None = None
        self.is_spectrogram_visible = False
        self.is_notes_visible = DEFAULT_NOTES_VISIBLE
        self.spectrogram_opacity = DEFAULT_SPECTROGRAM_OPACITY_PERCENT / 100
        self._spectrogram_keys: set[str] = set()
        self.marker_times: list[float] = []
        self.loop_range: tuple[float, float] | None = None
        self._init_note_editing()
        self._label_font = theme.ui_font(LABEL_FONT_SIZE)
        self._labels = TextAtlas(self._label_font, "roll.labels")
        self.is_fingering_visible = False
        self._finger_labels = TextAtlas(finger_font(), "roll.fingers")

    def _editable_layer(self) -> RollLayer | None:
        editor = self._editor
        if editor is None or editor.index is None:
            return None
        return next((layer for layer in self.layers if layer.is_hand_colored and layer.index is editor.index), None)

    def _note_rects(self, layer: RollLayer) -> tuple[np.ndarray, np.ndarray]:
        """Positions and rectangles (in widget pixels) of the visible notes of the layer."""
        plot = self.plot_rect()
        start, end = window_bounds(self.clock.now(), self.window_seconds)
        positions = layer.index.visible_positions(start, end)
        rects, _colors = build_roll_notes(layer.index.take(positions), None, layer.color, plot, start,
                                          plot.width() / (end - start), plot.height() / KEY_COUNT,
                                          self.transpose_semitones)
        return positions, rects

    def note_at(self, point: QPointF) -> int | None:
        """Index position of the note under the point, or None."""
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
        """Shows notes, lit keys and spectrogram `semitones` semitones higher (or lower), as it sounds; the note
        indexes are not touched."""
        self.transpose_semitones = semitones
        self.roll_lane.set_transpose(semitones)
        self.update()

    def set_layers(self, layers: list[RollLayer]) -> None:
        self.layers = layers
        self._refresh_roll_lane()
        self.data_changed()

    def _refresh_roll_lane(self) -> None:
        indexes = [layer.index for layer in self.layers]
        lines = [np.full(len(index), number, dtype=np.int32) for number, index in enumerate(indexes)]
        join = lambda arrays, dtype: np.concatenate(arrays) if arrays else np.zeros(0, dtype=dtype)
        self.roll_lane.set_notes(build_roll_lane_notes(
            join([index.starts for index in indexes], np.float64), join([index.ends for index in indexes], np.float64),
            join([index.pitches for index in indexes], np.int16), join(lines, np.int32),
            tuple(layer.color for layer in self.layers), join([index.velocities for index in indexes], np.int16),
            titles=tuple(layer.name for layer in self.layers) if len(self.layers) > 1 else (),
            glides=join_glide_paths([index.glides for index in indexes])))

    def roll_rect(self) -> QRectF:
        return QRectF(0.0, 0.0, float(self.width()), float(self.height()))

    def seek_time_at(self, x: float, y: float) -> float | None:
        """The time a click seeks to: by x over the notes, or that of the roll in Scroll or Falling; None where a
        click does not seek (the keyboard column)."""
        if not self.notes_mode:
            return super().seek_time_at(x, y)
        return self.roll_lane.time_at_point(x, y, self.roll_rect(), self.clock.now(), self.window_seconds)

    def set_spectrogram(self, tiles: SpectrogramTiles | None) -> None:
        """The roll owns its tiles: the previous ones stop loading."""
        if self.spectrogram is not None:
            self.spectrogram.cancel()
        self._connect_tiles(tiles)
        self.update()

    def set_markers(self, times: list[float]) -> None:
        self.marker_times = times
        self.update()

    def set_loop_range(self, loop_range: tuple[float, float] | None) -> None:
        self.loop_range = loop_range
        self.update()

    def plot_rect(self) -> QRectF:
        return QRectF(KEYBOARD_WIDTH, HEADER_HEIGHT, max(1, self.width() - KEYBOARD_WIDTH),
                      max(1, self.height() - HEADER_HEIGHT))

    def _row_top(self, pitch: int, plot: QRectF) -> float:
        return plot.top() + (HIGHEST_PITCH - pitch) * plot.height() / KEY_COUNT

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def _static_layers(self, renderer: ImageSink) -> None:
        """Background with the rows: painted with QPainter only when the size changes."""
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

    def _keyboard_image(self, renderer: ImageSink, plot: QRectF, row_height: float, now: float) -> None:
        """Keyboard on the left: small, repainted with QPainter (each row covers the label of the one below) only
        when what sounds changes."""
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
                key_width = KEYBOARD_WIDTH * (BLACK_KEY_SHARE if is_black else 1.0)
                painter.fillRect(QRectF(0, top, KEYBOARD_WIDTH, row_height), theme.KEY_WHITE_SHADE)
                painter.fillRect(QRectF(0, top, key_width, row_height),
                                 theme.KEY_BLACK if is_black else theme.KEY_WHITE)
                active = [layer.color for layer, pitches in zip(self.layers, sounding, strict=False)
                          if pitch in pitches]
                for position, color in enumerate(active):
                    share = row_height / len(active)
                    painter.fillRect(QRectF(0, top + position * share, KEYBOARD_WIDTH, share), color)
                if pitch % 12 == 0:
                    painter.setPen(theme.KEY_LABEL)
                    painter.drawText(QPointF(KEYBOARD_WIDTH - 22, top + row_height - 1), pitch_name(pitch))
            painter.setPen(QPen(theme.KEY_LABEL, 1))
            painter.drawLine(QPointF(KEYBOARD_WIDTH, plot.top()), QPointF(KEYBOARD_WIDTH, plot.bottom()))
            painter.end()
            self._keyboard_key = key
        renderer.set_image("roll.keyboard", self._keyboard_image_cache, key)

    def _add_snapped(self, batch: QuadBatch, rects, colors, clip: QRectF) -> None:
        """Rectangles with sharp edges (without antialiasing) clipped to `clip`."""
        rects = np.asarray(rects, dtype=np.float64).reshape(-1, 4)
        if not len(rects):
            return
        snapped = snap_rects(rects, self.devicePixelRatioF())
        clipped, _uvs, keep = clip_rects(snapped, None, clip)
        if not len(clipped):
            return
        colors = np.asarray(colors, dtype=np.float32)
        batch.add_shapes(clipped, colors if colors.ndim == 1 else colors[keep])

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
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
                self._add_notes(batch, layer, plot, start, end, seconds_to_x, row_height)
        self._add_band(batch, plot)
        self._add_header(batch, renderer, plot, start, end, seconds_to_x)
        self._keyboard_image(renderer, plot, row_height, now)
        batch.add_image("roll.keyboard", 0.0, 0.0, KEYBOARD_WIDTH + 1, height)
        playhead_x = plot.left() + (now - start) * seconds_to_x
        self._add_snapped(batch, [(playhead_x - 1, plot.top() - 1, 2, plot.height() + 2)], premultiplied(theme.DANGER),
                          QRectF(0, 0, width, height))
        self._finger_labels.register(renderer)

    def _add_spectrogram(self, batch: QuadBatch, renderer: ImageSink, plot: QRectF, start: float, end: float) -> None:
        """Only the tiles drawn in this frame stay on the GPU; the others are released."""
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

    def _add_notes(self, batch: QuadBatch, layer: RollLayer, plot: QRectF, start: float, end: float,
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
        grown = outline_rects(rects)
        if grown is not None:
            self._add_snapped(batch, grown, premultiplied(theme.NOTE_OUTLINE), plot)
        self._add_snapped(batch, rects, colors, plot)
        self._add_glides(batch, layer, plot, start, end, seconds_to_x, row_height)
        if layer.is_hand_colored:
            self._add_fingers(batch, layer, positions, rects, plot)

    def _add_glides(self, batch: QuadBatch, layer: RollLayer, plot: QRectF, start: float, end: float,
                    seconds_to_x: float, row_height: float) -> None:
        """The glides of the layer: the real curve from the note they leave to the one they reach, over the rows."""
        def to_point(times: np.ndarray, pitches: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            rows = HIGHEST_PITCH - pitches - self.transpose_semitones
            return plot.left() + (times - start) * seconds_to_x, plot.top() + rows * row_height + row_height / 2.0

        add_glide_lines(batch, glide_rects(layer.index.glides, start, end, to_point), plot)

    def _add_fingers(self, batch: QuadBatch, layer: RollLayer, positions: np.ndarray, rects: np.ndarray,
                     plot: QRectF) -> None:
        """The suggested finger at the start of each note that fits whole in the notes area."""
        if not self.is_fingering_visible:
            return
        fingers = fingers_at(layer.index, positions)
        if fingers is None:
            return
        ratio = self.devicePixelRatioF()
        for (x, y, width, note_height), finger in zip(rects.tolist(), fingers.tolist(), strict=True):
            is_too_small = width < MIN_LABELED_NOTE_WIDTH or note_height < MIN_LABELED_NOTE_HEIGHT
            is_outside = (x < plot.left() or x + width > plot.right() or y < plot.top()
                          or y + note_height > plot.bottom())
            if finger == 0 or is_too_small or is_outside:
                continue
            self._finger_labels.add_text(batch, str(finger), x + (width - DIGIT_WIDTH) / 2,
                                         y + (note_height + FINGER_FONT_PIXELS * 0.7) / 2, FINGER_COLOR, ratio)

    def _add_header(self, batch: QuadBatch, renderer: ImageSink, plot: QRectF, start: float, end: float,
                    seconds_to_x: float) -> None:
        ratio = self.devicePixelRatioF()
        batch.add_rect(0.0, 0.0, float(self.width()), HEADER_HEIGHT, theme.SURFACE)
        step = 1.0 if self.window_seconds <= 15 else (5.0 if self.window_seconds <= 40 else 10.0)
        label_step = 2.0 if step == 1.0 and self.window_seconds > 8 else step
        second = int(start // label_step) * label_step
        while second <= end:
            x = plot.left() + (second - start) * seconds_to_x
            # A beat whose line already passed the edge of the keyboard is not labeled: its label would be cut beside
            # the source name ("piano-stem 36") and would read as the first beat.
            if second >= 0 and x >= plot.left():
                self._labels.add_text(batch, format_clock(second), x + 3, HEADER_HEIGHT - 5, theme.TEXT_MUTED, ratio)
            second += label_step
        # The sources go over the keyboard column, where there are no time labels.
        names = " + ".join(layer.name for layer in self.layers)
        if names:
            batch.add_rect(0.0, 0.0, KEYBOARD_WIDTH, HEADER_HEIGHT, theme.SURFACE)
            metrics = QFontMetricsF(self._label_font)
            elided = source_label(names, metrics)
            baseline = (HEADER_HEIGHT - metrics.height()) / 2 + metrics.ascent()
            self._labels.add_text(batch, elided, SOURCE_LABEL_MARGIN, baseline, theme.TEXT, ratio)
        self._labels.register(renderer)


class OffscreenPianoRoll(PianoRollScene, OffscreenSurface):
    """The roll offscreen (viewer engine), with its own clock stopped at the time of each frame."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_piano_roll(self.offscreen_clock)


class PianoRollWidget(PianoRollScene, RhiCanvas):
    """The roll in its QRhi widget: click and drag to seek, note selection, zoom with the wheel."""

    seek_requested = Signal(float)
    window_changed = Signal(float)
    context_menu_requested = Signal(QPoint)

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self._init_piano_roll(clock)
        self._gesture = PointerGesture()
        # The same minimum as the falling notes and the other viewers: with the stage split and the jobs panel open the
        # 1000 px tall window must not grow.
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
        if kind == GESTURE_BOX:
            self._band = self._gesture.box(position)
            self.update()
        elif kind in (GESTURE_SCRUB, GESTURE_IDLE) and position.x() >= KEYBOARD_WIDTH:
            self.seek_requested.emit(max(0.0, self.time_at_x(position.x())))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._editor is None:
            return
        finish_gesture(self._editor, self._gesture, self.notes_in, event.position())
        self._band = None
        self.update()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """Right click on a note: if it was not chosen it becomes the selection, and the hands menu opens."""
        editor = self._editor
        if editor is not None and select_for_context_menu(editor, self.note_at(QPointF(event.pos()))):
            self.context_menu_requested.emit(event.globalPos())

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = wheel_steps(event)
        if steps:
            self.zoom(steps)
            event.accept()
