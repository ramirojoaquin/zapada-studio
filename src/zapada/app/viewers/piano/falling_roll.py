"""Falling notes: they fall toward the bottom edge, where the KeyboardWidget rests with the same key geometry."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QImage, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.gpu import ImageSink, QuadBatch, TextAtlas, new_layer, outline_rects, premultiplied
from zapada.app.ui.live_text import bind_tooltip, translate
from zapada.app.ui.note_gaps import trim_repeated_notes
from zapada.app.viewers.glide_lines import add_glide_lines, glide_rects
from zapada.app.viewers.note_index import HAND_UNKNOWN, VisibleNotes, transposed_key_index
from zapada.app.viewers.piano.finger_labels import (
    DIGIT_WIDTH,
    FINGER_COLOR,
    MIN_LABELED_NOTE_HEIGHT,
    MIN_LABELED_NOTE_WIDTH,
    finger_font,
    fingers_at,
)
from zapada.app.viewers.piano.hand_editing import NoteEditingScene, finish_gesture, select_for_context_menu
from zapada.app.viewers.piano.keyboard import VisualScene, VisualWidget
from zapada.app.viewers.piano.note_selection import (
    GESTURE_BOX,
    GESTURE_SCRUB,
    HALO_ALPHA,
    HALO_MARGIN,
    PointerGesture,
    halo_rects,
    lighten,
    rect_at_point,
    rects_in_box,
)
from zapada.app.viewers.piano.spectrogram import SpectrogramTiles, bin_columns, falling_tiles, key_centers
from zapada.app.viewers.viewer_engine import OffscreenSurface
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.keyboard_geometry import HIGHEST_PITCH, LOWEST_PITCH, KeyGeometry
from zapada.works.view_state import (
    DEFAULT_LOOKAHEAD_SECONDS,
    DEFAULT_NOTES_VISIBLE,
    DEFAULT_SPECTROGRAM_OPACITY_PERCENT,
    clamp_lookahead,
)

LOOKAHEAD_WHEEL_FACTOR = 1.15
SEEK_FRACTION_PER_NOTCH = 0.08
MIN_NOTE_HEIGHT = 3.0
NOTE_RADIUS = 3.5
NOTE_GAP = 1.5
ALPHA_BUCKETS = 16
TOP_FADE_HEIGHT = 56
GLOW_HEIGHT = 20
GLOW_ALPHA = 120
MIN_MEASURE_LABEL_SPACING = 34


@dataclass(frozen=True)
class KeyColumns:
    """Column of each key (index = pitch - 21) in arrays, to place all the notes at once."""

    x: np.ndarray
    width: np.ndarray
    is_black: np.ndarray

    @classmethod
    def from_geometry(cls, geometry: KeyGeometry) -> KeyColumns:
        keys = geometry.keys()
        return cls(np.array([key.x for key in keys], dtype=np.float64),
                   np.array([key.width for key in keys], dtype=np.float64),
                   np.array([key.is_black for key in keys], dtype=bool))


@dataclass(frozen=True)
class NoteColors:
    """Premultiplied colors: notes [source, hand, black, velocity step, active] and glows [source, hand]."""

    notes: np.ndarray
    glows: np.ndarray


@dataclass(frozen=True)
class NoteQuads:
    rects: np.ndarray
    colors: np.ndarray
    radii: np.ndarray
    glow_rects: np.ndarray
    glow_colors: np.ndarray
    kept: np.ndarray | None = None  # position, among the visible notes, of each rectangle


def build_note_quads(visible: VisibleNotes, columns: KeyColumns, now: float, height: float, lookahead: float,
                     source: int, is_split: bool, colors: NoteColors, transpose: int = 0) -> NoteQuads | None:
    """Rounded rectangles of the visible notes and the glow of the sounding ones, without Python loops.

    The note rests its start on the bottom edge minus NOTE_GAP, measures at least MIN_NOTE_HEIGHT, stops 2 px below
    the next note of its key (note_gaps.trim_repeated_notes), takes the column of its key minus 1 px per side (half a
    column per source when two are compared) and takes the color of its hand, lighter while it sounds. `transpose`
    shifts the notes that many semitones and drops the ones that leave the 88 keys."""
    if len(visible.starts) == 0:
        return None
    key, keep = transposed_key_index(visible.pitches, transpose)
    left = columns.x[key] + 1.0
    width = columns.width[key] - 2.0
    keep &= columns.width[key] > 0
    if is_split:
        width = np.maximum(1.0, width / 2)
        left = left + width * source
    keep &= width >= 1.0
    pixels_per_second = height / lookahead
    bottom = np.minimum(height, height - (visible.starts - now) * pixels_per_second - NOTE_GAP)
    top = height - (visible.ends - now) * pixels_per_second
    top = np.where(bottom - top < MIN_NOTE_HEIGHT, bottom - MIN_NOTE_HEIGHT, top)
    top = -trim_repeated_notes(-bottom, -top, key, MIN_NOTE_HEIGHT)
    is_active = visible.starts <= now
    hands = visible.hands
    hand = np.full(len(key), HAND_UNKNOWN, dtype=np.int64) if hands is None else hands.astype(np.int64)
    velocity = visible.velocities.astype(np.float64)
    strength = np.where(velocity <= 0, 0.92, 0.45 + 0.55 * np.minimum(velocity, 127) / 127)
    bucket = np.minimum(ALPHA_BUCKETS - 1, (strength * ALPHA_BUCKETS).astype(np.int64))
    note_colors = colors.notes[source, hand, columns.is_black[key].astype(np.int64), bucket, is_active.astype(np.int64)]
    rects = np.stack([left, top, width, bottom - top], axis=1)[keep]
    radii = np.minimum(NOTE_RADIUS, width / 3)[keep]
    active = keep & is_active
    glow_rects = np.stack([left - 2.0, np.full(len(key), height - GLOW_HEIGHT), width + 4.0,
                           np.full(len(key), float(GLOW_HEIGHT))], axis=1)[active]
    glow_colors = colors.glows[source, hand][active]
    return NoteQuads(rects, note_colors[keep], radii, glow_rects, glow_colors, np.flatnonzero(keep))


class FallingRollScene(VisualScene, NoteEditingScene):
    """Notes falling toward the keyboard, without a widget: drawn in their QRhi widget or offscreen (viewer engine).
    Columns identical to the keyboard's with the same configuration."""

    def _init_falling_roll(self) -> None:
        self._lookahead = DEFAULT_LOOKAHEAD_SECONDS
        self._measure_times = np.zeros(0)
        self._measure_numbers = np.zeros(0, dtype=np.int32)
        self._background = QImage()
        self._background_key: tuple | None = None
        self._colors: NoteColors | None = None
        self._columns: KeyColumns | None = None
        self._columns_version = -1
        self.spectrogram: SpectrogramTiles | None = None
        self.is_spectrogram_visible = False
        self.is_notes_visible = DEFAULT_NOTES_VISIBLE
        self.spectrogram_opacity = DEFAULT_SPECTROGRAM_OPACITY_PERCENT / 100
        self._spectrogram_keys: set[str] = set()
        self._bin_columns: tuple[np.ndarray, np.ndarray] | None = None
        self._bin_columns_key: tuple | None = None
        label_font = QFont()
        label_font.setPixelSize(10)
        self._labels = TextAtlas(label_font, "falling.labels")
        self.is_fingering_visible = False
        self._finger_labels = TextAtlas(finger_font(), "falling.fingers")
        self._init_note_editing()

    def set_lookahead(self, seconds: float) -> None:
        self._lookahead = clamp_lookahead(seconds)
        self.update()

    def _editable_quads(self, now: float) -> tuple[np.ndarray, NoteQuads | None]:
        """Positions of the visible notes of the first source and their rectangles."""
        index = self._index
        if self._editor is None or index is None or index is not self._editor.index or len(index) == 0:
            return np.zeros(0, dtype=np.int64), None
        positions = index.visible_positions(now, now + self._lookahead)
        is_split = self._second_index is not None and len(self._second_index) > 0
        quads = build_note_quads(index.take(positions), self._key_columns(), now, float(self.height()),
                                 self._lookahead, 0, is_split, self._note_colors(), self.transpose_semitones)
        return positions, quads

    def note_at(self, point: QPointF) -> int | None:
        """Index position of the note under the point, or None."""
        if not self.is_notes_visible:
            return None
        positions, quads = self._editable_quads(self.current_time())
        if quads is None:
            return None
        found = rect_at_point(quads.rects, point.x(), point.y())
        return None if found is None else int(positions[quads.kept[found]])

    def notes_in(self, box: QRectF) -> np.ndarray:
        if not self.is_notes_visible:
            return np.zeros(0, dtype=np.int64)
        positions, quads = self._editable_quads(self.current_time())
        if quads is None:
            return np.zeros(0, dtype=np.int64)
        return positions[quads.kept[rects_in_box(quads.rects, box)]]

    def lookahead(self) -> float:
        return self._lookahead

    def set_measures(self, times: np.ndarray | list[float], numbers: np.ndarray | list[int] | None = None) -> None:
        """Measures to mark with a line; without useful arguments (empty list) they are hidden."""
        self._measure_times = np.asarray(times, dtype=np.float64)
        count = len(self._measure_times)
        self._measure_numbers = (np.asarray(numbers, dtype=np.int32) if numbers is not None
                                 else np.arange(1, count + 1, dtype=np.int32))
        self.update()

    def set_spectrogram(self, tiles: SpectrogramTiles | None) -> None:
        """The tiles are the same (and the same cache) the piano roll uses; nothing is cancelled here."""
        self._connect_tiles(tiles)
        self._bin_columns_key = None
        self.update()

    def _palette_changed(self) -> None:
        self._colors = None
        self._background_key = None
        super()._palette_changed()

    def _note_colors(self) -> NoteColors:
        """Lighter if it sounds, darker on the black keys, opacity by velocity in 16 steps; the glow is the hand
        color with alpha 120."""
        if self._colors is not None:
            return self._colors
        table = np.zeros((2, 3, 2, ALPHA_BUCKETS, 2, 4), dtype=np.float32)
        glows = np.zeros((2, 3, 4), dtype=np.float32)
        for source in range(2):
            for hand in range(3):
                base = self._palette.compare if source else self._palette.hand_color(hand)
                glow = QColor(base)
                glow.setAlpha(GLOW_ALPHA)
                glows[source, hand] = premultiplied(glow)
                for is_black in range(2):
                    for bucket in range(ALPHA_BUCKETS):
                        for is_active in range(2):
                            color = QColor(base)
                            if is_active:
                                color = color.lighter(128)
                            elif is_black:
                                color = color.darker(112)
                            color.setAlpha(255 if is_active
                                           else round(255 * (0.5 + 0.5 * (bucket + 1) / ALPHA_BUCKETS)))
                            table[source, hand, is_black, bucket, is_active] = premultiplied(color)
        self._colors = NoteColors(table, glows)
        return self._colors

    def _key_columns(self) -> KeyColumns:
        if self._columns is None or self._columns_version != self.geometry_version():
            self._columns = KeyColumns.from_geometry(self.key_geometry())
            self._columns_version = self.geometry_version()
        return self._columns

    def _background_image(self) -> QImage:
        key = (self.width(), self.height(), self.devicePixelRatioF(), self.geometry_version(), theme.revision())
        if self._background_key == key:
            return self._background
        palette = self._palette
        image = new_layer(self.width(), self.height(), self.devicePixelRatioF())
        image.fill(palette.background)
        painter = QPainter(image)
        geometry = self.key_geometry()
        height = float(self.height())
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            rect = geometry.key(pitch)
            if rect.is_black and rect.width > 0:
                painter.fillRect(QRectF(rect.x, 0, rect.width, height), palette.lane_black)
        painter.setPen(QPen(palette.guide, 1))
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            if pitch % 12 == 0 and geometry.is_visible(pitch):
                x = round(geometry.edge_position(pitch, "left")) + 0.5
                painter.drawLine(QPointF(x, 0), QPointF(x, height))
        painter.end()
        self._background = image
        self._background_key = key
        return image

    def time_to_y(self, seconds: float, now: float) -> float:
        height = self.height()
        return height - (seconds - now) * height / self._lookahead

    def clear_color(self) -> QColor:
        return QColor(self._palette.background)

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
        width, height = float(self.width()), float(self.height())
        background = self._background_image()
        renderer.set_image("falling.background", background, self._background_key)
        batch.add_image("falling.background", 0.0, 0.0, width, height)
        now = self.current_time()
        self._add_spectrogram(batch, renderer, now)
        self._add_measures(batch, now)
        if not self.is_notes_visible:
            pass
        elif self._second_index is not None and len(self._second_index) > 0:
            self._add_notes(batch, self._index, now, 0, True)
            self._add_notes(batch, self._second_index, now, 1, True)
        else:
            self._add_notes(batch, self._index, now, 0, False)
        self._add_band(batch)
        fade_height = float(min(TOP_FADE_HEIGHT, self.height() // 4))
        clear = QColor(self._palette.background)
        clear.setAlpha(0)
        batch.add_gradient(0.0, 0.0, width, fade_height, self._palette.background, clear)
        batch.add_rect(0.0, height - 1, width, 1.0, theme.GRID_LINE)
        self._labels.register(renderer)
        self._finger_labels.register(renderer)

    def _spectrogram_columns(self) -> tuple[np.ndarray, np.ndarray]:
        """Left and right of each spectrogram bin, recomputed only if the keys move."""
        key = (self.geometry_version(), self.width(), id(self.spectrogram), self.transpose_semitones)
        if self._bin_columns_key != key:
            geometry = self.key_geometry()
            pitches = range(LOWEST_PITCH, HIGHEST_PITCH + 1)
            centers = key_centers([geometry.edge_position(pitch, "left") for pitch in pitches],
                                  [geometry.edge_position(pitch, "right") for pitch in pitches])
            self._bin_columns = bin_columns(self.spectrogram.info, centers, float(self.width()),
                                            self.transpose_semitones)
            self._bin_columns_key = key
        return self._bin_columns

    def _add_spectrogram(self, batch: QuadBatch, renderer: ImageSink, now: float) -> None:
        """Under the notes and the lines: each tile goes to the GPU unrotated and the shader reads it transposed,
        with one rectangle per bin in the column of its pitch. Tiles no longer visible are released."""
        drawn: set[str] = set()
        if self.is_spectrogram_visible and self.spectrogram is not None:
            tiles = self.spectrogram
            window_end = now + self._lookahead
            images = {}
            for index in tiles.visible_tile_indexes(now, window_end):
                image = tiles.tile_image(index)
                if image is not None:
                    images[index] = image
            tiles.request_tile(tiles.visible_tile_indexes(now, window_end).stop)
            left, right = self._spectrogram_columns()
            widths = {index: image.width() for index, image in images.items()}
            for tile in falling_tiles(tiles.info, widths, left, right, now, float(self.height()), self._lookahead):
                key = f"falling.cqt.{tile.index}"
                drawn.add(key)
                renderer.set_image(key, images[tile.index], images[tile.index].cacheKey())
                batch.add_images(key, tile.rects, tile.uvs, self.spectrogram_opacity, is_transposed=True)
        for key in self._spectrogram_keys - drawn:
            renderer.discard_image(key)
        self._spectrogram_keys = drawn

    def _add_measures(self, batch: QuadBatch, now: float) -> None:
        times = self._measure_times
        if len(times) == 0:
            return
        first = int(np.searchsorted(times, now, side="left"))
        last = int(np.searchsorted(times, now + self._lookahead, side="right"))
        if last <= first:
            return
        height = self.height()
        spacing = height / self._lookahead * self._typical_measure_seconds(first, last)
        ys = height - (times[first:last] - now) * height / self._lookahead
        lines = np.zeros((last - first, 4))
        lines[:, 1] = np.round(ys)
        lines[:, 2] = self.width()
        lines[:, 3] = 1.0
        batch.add_shapes(lines, premultiplied(self._palette.measure_line))
        if spacing >= MIN_MEASURE_LABEL_SPACING:
            ratio = self.devicePixelRatioF()
            for position, y in zip(range(first, last), ys.tolist(), strict=False):
                self._labels.add_text(batch, str(int(self._measure_numbers[position])), 5.0, y - 3,
                                      self._palette.text_muted, ratio)

    def _typical_measure_seconds(self, first: int, last: int) -> float:
        if last - first >= 2:
            return float(self._measure_times[last - 1] - self._measure_times[first]) / (last - first - 1)
        return 2.0

    def _add_notes(self, batch: QuadBatch, index, now: float, source: int, is_split: bool) -> None:
        if index is None or len(index) == 0:
            return
        positions = index.visible_positions(now, now + self._lookahead)
        quads = build_note_quads(index.take(positions), self._key_columns(), now, float(self.height()),
                                 self._lookahead, source, is_split, self._note_colors(), self.transpose_semitones)
        if quads is None:
            return
        colors = quads.colors
        editor = self._editor
        if editor is not None and source == 0 and index is editor.index and editor.has_selection():
            selected = editor.mask[positions[quads.kept]]
            if selected.any():
                batch.add_shapes(halo_rects(quads.rects[selected]), np.full(4, HALO_ALPHA, dtype=np.float32),
                                 radius=quads.radii[selected] + HALO_MARGIN)
                colors = colors.copy()
                colors[selected] = lighten(colors[selected])
        grown = outline_rects(quads.rects)
        if grown is not None:
            batch.add_shapes(grown, premultiplied(theme.NOTE_OUTLINE), radius=quads.radii + theme.note_outline_width())
        batch.add_shapes(quads.rects, colors, radius=quads.radii)
        self._add_glides(batch, index, now)
        if len(quads.glow_rects):
            height = float(self.height())
            batch.add_shapes(quads.glow_rects, np.zeros_like(quads.glow_colors), colors1=quads.glow_colors,
                             gradient=np.tile([height - GLOW_HEIGHT, height], (len(quads.glow_rects), 1)))
        self._add_fingers(batch, index, positions[quads.kept], quads.rects)

    def _add_glides(self, batch: QuadBatch, index, now: float) -> None:
        """The glides of the source: the real curve from the note they leave to the one they reach, across the key
        columns as it falls."""
        columns = self._key_columns()
        centers = columns.x + columns.width / 2.0
        keys = np.arange(len(centers))
        height = float(self.height())

        def to_point(times: np.ndarray, pitches: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            xs = np.interp(pitches + self.transpose_semitones - LOWEST_PITCH, keys, centers)
            return xs, height - (times - now) * height / self._lookahead

        add_glide_lines(batch, glide_rects(index.glides, now, now + self._lookahead, to_point, is_vertical=True),
                        QRectF(0.0, 0.0, float(self.width()), height))

    def _add_fingers(self, batch: QuadBatch, index, positions: np.ndarray, rects: np.ndarray) -> None:
        """The suggested finger at the bottom edge of each note, where it is played."""
        if not self.is_fingering_visible:
            return
        fingers = fingers_at(index, positions)
        if fingers is None:
            return
        ratio = self.devicePixelRatioF()
        height = float(self.height())
        for (x, y, width, note_height), finger in zip(rects.tolist(), fingers.tolist(), strict=True):
            if finger == 0 or width < MIN_LABELED_NOTE_WIDTH or note_height < MIN_LABELED_NOTE_HEIGHT:
                continue
            baseline = min(y + note_height, height) - 5.0
            self._finger_labels.add_text(batch, str(finger), x + (width - DIGIT_WIDTH) / 2, baseline, FINGER_COLOR,
                                         ratio)



class OffscreenFallingRoll(FallingRollScene, OffscreenSurface):
    """The falling notes offscreen (viewer engine), with their own clock stopped at the time of each frame."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_visual(self.offscreen_clock)
        self._init_falling_roll()

    def offscreen_resized(self) -> None:
        self._invalidate_geometry()


class FallingRollWidget(FallingRollScene, VisualWidget):
    """The falling notes in their QRhi widget: wheel, drag, note selection and hands menu."""

    lookahead_changed = Signal(float)
    seek_requested = Signal(float)
    context_menu_requested = Signal(QPoint)

    def __init__(self, clock: PlaybackClock | None = None, parent: QWidget | None = None) -> None:
        VisualWidget.__init__(self, clock, parent)
        self._init_falling_roll()
        self._drag_start_y: float | None = None
        self._drag_start_time = 0.0
        self._gesture = PointerGesture()
        self.setMinimumHeight(40)
        bind_tooltip(self, lambda: translate(
            "Visualization",
            "Wheel: seek. Ctrl+wheel: change how much of the future is visible. Drag: scrub. "
            "Click: select a note. Shift+click: add or remove. Ctrl+drag: select a box. Right click: change hand."))

    def sizeHint(self) -> QSize:
        return QSize(880, 420)

    def set_lookahead(self, seconds: float) -> None:
        previous = self._lookahead
        super().set_lookahead(seconds)
        if self._lookahead != previous:
            self.lookahead_changed.emit(self._lookahead)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if not delta:
            return
        notches = delta / 120.0
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_lookahead(self._lookahead * LOOKAHEAD_WHEEL_FACTOR ** -notches)
        else:
            target = self.current_time() + notches * self._lookahead * SEEK_FRACTION_PER_NOTCH
            self.seek_requested.emit(max(0.0, target))
        event.accept()

    def _start_scrub(self, y: float) -> None:
        self._drag_start_y = y
        self._drag_start_time = self.current_time()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position()
        self._start_scrub(position.y())
        if self._editor is None:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        self._gesture.begin(position, event.modifiers(), self.note_at(position))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_start_y is None:
            return
        position = event.position()
        kind = self._gesture.move(position) if self._editor is not None else GESTURE_SCRUB
        if kind == GESTURE_BOX:
            self._band = self._gesture.box(position)
            self.update()
        elif kind == GESTURE_SCRUB:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            moved = position.y() - self._drag_start_y
            self.seek_requested.emit(max(0.0, self._drag_start_time + moved * self._lookahead / self.height()))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._editor is not None:
            finish_gesture(self._editor, self._gesture, self.notes_in, event.position())
            self._band = None
            self.update()
        self._drag_start_y = None
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """Right click on a note: if it was not chosen it becomes the selection, and the hands menu opens."""
        editor = self._editor
        if editor is not None and select_for_context_menu(editor, self.note_at(QPointF(event.pos()))):
            self.context_menu_requested.emit(event.globalPos())
