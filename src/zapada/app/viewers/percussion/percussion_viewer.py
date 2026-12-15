"""Percussion viewer: the hits of a percussion part (Latin, orchestral, hand or electronic percussion, docs/formats.md
"Percussion notes") with one lane per instrument, the ones the part has, from top to bottom as `percussion_sounds.toml`
orders them and the unnamed ones ("Percussion 1, 2...") at the bottom.

- Each hit is a block whose size and opacity follow its strength; a muted or closed stroke (a muted conga, a closed
  triangle) is hollow, and the drums of a lane with several (congas, bongos, timbales, toms) carry their number (1 the
  highest).
- The hit that sounds is lit (full opacity with a mark at the playhead) and so is its lane name; the next hit of each
  lane carries the glow ring of the notes about to sound, like the roll.
- "1 and 2 and" ruler on top with the beats and measures of the work, like the drums viewer.

It is a GPU scene like the drums: one batch per frame, in its QRhi widget and offscreen with the viewer engine. A drum
kit part also shows here, each piece in its lane; its own viewer is the drums one.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.data_names import percussion_lane_name
from zapada.app.ui.gpu import ImageSink, QuadBatch, TextAtlas, premultiplied
from zapada.app.viewers.drums.drum_viewer import (
    BEAT_LINE,
    LANE_STRIPE,
    MEASURE_LINE,
    MIN_EIGHTH_SPACING,
    RULER_HEIGHT,
    STRIKE_SECONDS,
    and_label,
    hit_alpha,
    hit_scale,
)
from zapada.app.viewers.roll_lane import next_positions
from zapada.app.viewers.scrolling_scene import ScrollingCanvas, ScrollingScene
from zapada.app.viewers.time_window import BEATS_PER_MEASURE, count_marks
from zapada.app.viewers.viewer_engine import OffscreenSurface
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.percussion_sounds import PercussionLane, lane_of_note, lane_order, sound_of_note

DEFAULT_PERCUSSION_WINDOW_SECONDS = 4.0
# Wide enough for the longest English lane name ("Shakers or tambourine") at 12 px with its margins.
LABEL_COLUMN_WIDTH = 156
LANE_MARGIN = 6
HIT_FILL = 0.66
MAX_HIT_SIZE = 40.0
MIN_HIT_SIZE = 6.0
HOLLOW_ARTICULATIONS = frozenset({"muted", "closed", "pedal"})
NEXT_RING = 2.0


@dataclass(frozen=True)
class PercussionHits:
    """The hits of a part, sorted by start, and the lanes they use (top to bottom). `lanes` is the index into
    `lane_ids`; `drums`, the number of the drum in its lane (0 if the lane has one); `unknown` counts the notes of no
    lane."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    velocities: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    lanes: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    drums: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    is_hollow: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    lane_list: tuple[PercussionLane, ...] = ()
    unknown: int = 0

    def __len__(self) -> int:
        return len(self.starts)

    @property
    def lane_ids(self) -> tuple[str, ...]:
        return tuple(lane.id for lane in self.lane_list)


def build_percussion_hits(starts: np.ndarray, pitches: np.ndarray, velocities: np.ndarray) -> PercussionHits:
    """Puts each note in its lane (zapada.instruments.percussion_sounds): only the lanes the part has."""
    starts = np.asarray(starts, dtype=np.float64)
    pitches = np.asarray(pitches, dtype=np.int32)
    velocities = np.asarray(velocities, dtype=np.int32)
    lanes = [lane_of_note(int(pitch)) for pitch in pitches]
    kept = np.array([lane is not None for lane in lanes], dtype=bool)
    present = sorted({lane.id: lane for lane in lanes if lane is not None}.values(), key=lane_order)
    position_of = {lane.id: position for position, lane in enumerate(present)}
    order = np.flatnonzero(kept)[np.argsort(starts[kept], kind="stable")]
    sounds = [sound_of_note(int(pitches[position])) for position in order]
    return PercussionHits(
        starts=starts[order],
        velocities=velocities[order].astype(np.int16),
        lanes=np.array([position_of[lanes[position].id] for position in order], dtype=np.int16),
        drums=np.array([sound.drum if sound is not None else 0 for sound in sounds], dtype=np.int8),
        is_hollow=np.array([sound is not None and sound.articulation in HOLLOW_ARTICULATIONS for sound in sounds],
                           dtype=bool),
        lane_list=tuple(present),
        unknown=int(np.count_nonzero(~kept)),
    )


class PercussionScene(ScrollingScene):
    """Percussion lanes with the hits passing the playhead. Not a widget."""

    min_window_seconds = 1.5
    max_window_seconds = 16.0
    label_column_width = LABEL_COLUMN_WIDTH

    def _init_percussion(self, clock: PlaybackClock) -> None:
        self._init_scrolling(clock, DEFAULT_PERCUSSION_WINDOW_SECONDS)
        self.hits = PercussionHits()
        self.measure_times = np.zeros(0)
        self.note_color = QColor(theme.VIOLET)
        label_font = QFont()
        label_font.setPixelSize(12)
        self._labels = TextAtlas(label_font, "percussion.labels")
        self._label_metrics = QFontMetricsF(label_font)
        number_font = QFont()
        number_font.setPixelSize(11)
        number_font.setBold(True)
        self._numbers = TextAtlas(number_font, "percussion.numbers")

    def set_hits(self, hits: PercussionHits) -> None:
        self.hits = hits
        self.data_changed()

    def set_measure_times(self, measure_times: np.ndarray) -> None:
        self.measure_times = np.asarray(measure_times, dtype=np.float64)
        self.update()

    def set_note_color(self, color: QColor) -> None:
        self.note_color = QColor(color)
        self.update()

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def lane_rect(self, lane: str) -> QRectF | None:
        """The lane of an instrument (None if the part does not have it)."""
        lanes = self.hits.lane_ids
        if lane not in lanes:
            return None
        top = RULER_HEIGHT + LANE_MARGIN
        height = max(1.0, (self.height() - top - LANE_MARGIN) / len(lanes))
        return QRectF(0.0, top + lanes.index(lane) * height, float(self.width()), height)

    def struck_lanes(self, now: float) -> frozenset[str]:
        """The lanes with a hit sounding at `now` (lit)."""
        hits = self.hits
        first = int(np.searchsorted(hits.starts, now - STRIKE_SECONDS, side="right"))
        last = int(np.searchsorted(hits.starts, now, side="right"))
        return frozenset(hits.lane_ids[int(lane)] for lane in hits.lanes[first:last])

    def next_hits(self, now: float) -> np.ndarray:
        """The position of the next hit of each lane (the first one after `now`)."""
        return next_positions(self.hits.starts, self.hits.lanes, now)

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
        ratio = self.devicePixelRatioF()
        width, height = float(self.width()), float(self.height())
        plot = self.plot_rect()
        now = self.clock.now()
        start, end = self.visible_window()
        seconds_to_x = plot.width() / (end - start)
        self._prepare_texts(ratio)
        self._add_lanes(batch, plot)
        self._add_ruler(batch, plot, start, end, seconds_to_x, ratio)
        self._add_hits(batch, plot, now, start, end, seconds_to_x, ratio)
        playhead_x = plot.left() + (now - start) * seconds_to_x
        batch.add_rect(playhead_x - 1.0, 0.0, 2.0, height, theme.DANGER)
        # The label column goes on top: the hits already passed hide under it.
        batch.add_rect(0.0, 0.0, plot.left(), height, theme.SURFACE)
        batch.add_rect(plot.left() - 0.5, 0.0, 1.0, height, theme.BORDER)
        self._add_lane_labels(batch, now, ratio)
        batch.add_rect(0.0, height - 1.0, width, 1.0, theme.GRID_LINE)
        for atlas in (self._labels, self._numbers):
            atlas.register(renderer)

    def _prepare_texts(self, ratio: float) -> None:
        """Adds to the atlas all the texts the frame may use before drawing (see DrumScene._prepare_texts)."""
        for lane in self.hits.lane_list:
            for color in (theme.TEXT, theme.TEXT_MUTED):
                self._labels.entry(self.lane_label(lane), color, ratio)
        self._labels.entry(and_label(), theme.TEXT_FAINT, ratio)
        for beat in range(1, BEATS_PER_MEASURE + 1):
            for color in (theme.TEXT, theme.TEXT_MUTED):
                self._labels.entry(str(beat), color, ratio)
        for number in range(1, int(self.hits.drums.max(initial=0)) + 1):
            self._numbers.entry(str(number), theme.ON_ACCENT, ratio)

    def _add_lanes(self, batch: QuadBatch, plot: QRectF) -> None:
        for index, lane in enumerate(self.hits.lane_ids):
            rect = self.lane_rect(lane)
            if index % 2 == 0:
                batch.add_rect(plot.left(), rect.top(), plot.width(), rect.height(), LANE_STRIPE)
            batch.add_rect(plot.left(), rect.bottom() - 0.5, plot.width(), 1.0, theme.BORDER)

    def lane_label(self, lane: PercussionLane) -> str:
        """The lane's name as it fits in the label column (a long one is cut; hovering it shows it whole)."""
        return self._label_metrics.elidedText(percussion_lane_name(lane), Qt.TextElideMode.ElideRight,
                                              self.label_column_width - 2 * theme.SPACE_3)

    def _add_lane_labels(self, batch: QuadBatch, now: float, ratio: float) -> None:
        struck = self.struck_lanes(now)
        for lane in self.hits.lane_list:
            rect = self.lane_rect(lane.id)
            is_struck = lane.id in struck
            if is_struck:
                batch.add_rect(0.0, rect.top(), 3.0, rect.height(), self.note_color)
            self._labels.add_text(batch, self.lane_label(lane), theme.SPACE_3, rect.center().y() + 4.0,
                                  theme.TEXT if is_struck else theme.TEXT_MUTED, ratio)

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

    def _hit_size(self) -> float:
        lanes = self.hits.lane_ids
        rect = self.lane_rect(lanes[0]) if lanes else None
        return 0.0 if rect is None else min(MAX_HIT_SIZE, rect.height() * HIT_FILL)

    def _add_hits(self, batch: QuadBatch, plot: QRectF, now: float, start: float, end: float, seconds_to_x: float,
                  ratio: float) -> None:
        hits = self.hits
        if not len(hits):
            return
        full_size = self._hit_size()
        margin_seconds = full_size / seconds_to_x
        first = int(np.searchsorted(hits.starts, start - margin_seconds, side="left"))
        last = int(np.searchsorted(hits.starts, end + margin_seconds, side="right"))
        scales = hit_scale(hits.velocities[first:last])
        alphas = hit_alpha(hits.velocities[first:last])
        coming = set(self.next_hits(now).tolist())
        lane_ids = hits.lane_ids
        for offset, position in enumerate(range(first, last)):
            rect = self.lane_rect(lane_ids[int(hits.lanes[position])])
            center_y = rect.center().y()
            hit_start = float(hits.starts[position])
            x = plot.left() + (hit_start - start) * seconds_to_x
            size = max(MIN_HIT_SIZE, full_size * float(scales[offset]))
            color = QColor(self.note_color)
            is_struck = hit_start <= now < hit_start + STRIKE_SECONDS
            color.setAlphaF(1.0 if is_struck else float(alphas[offset]))
            if position in coming:
                glow = size + 2 * (NEXT_RING + 2.0)
                batch.add_shapes(np.array([[x - glow / 2, center_y - glow / 2, glow, glow]]),
                                 premultiplied(theme.NOTE_GLOW), radius=min(8.0, glow / 3))
            if bool(hits.is_hollow[position]):
                self._add_ring(batch, x, center_y, size, color, max(2.0, size * 0.18))
            else:
                batch.add_shapes(np.array([[x - size / 2, center_y - size / 2, size, size]]), premultiplied(color),
                                 radius=min(6.0, size / 3))
                number = int(hits.drums[position])
                if number and size >= 14.0:
                    label = str(number)
                    label_width = self._numbers.entry(label, theme.ON_ACCENT, ratio).logical_width
                    self._numbers.add_text(batch, label, x - label_width / 2, center_y + 4.0, theme.ON_ACCENT, ratio)
            if is_struck:
                batch.add_rect(x - 1.0, center_y - size / 2 - 3.0, 2.0, size + 6.0, theme.PLAYHEAD)

    @staticmethod
    def _add_ring(batch: QuadBatch, x: float, y: float, size: float, color: QColor, thickness: float) -> None:
        """A hollow block: the block in the color and the center in the background."""
        inner = max(1.0, size - 2 * thickness)
        batch.add_shapes(np.array([[x - size / 2, y - size / 2, size, size]]), premultiplied(color),
                         radius=min(6.0, size / 3))
        batch.add_shapes(np.array([[x - inner / 2, y - inner / 2, inner, inner]]), premultiplied(theme.BACKGROUND),
                         radius=min(4.0, inner / 3))


class PercussionWidget(PercussionScene, ScrollingCanvas):
    """The percussion in its QRhi widget."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        ScrollingCanvas.__init__(self, parent)
        self._init_percussion(clock)

    def hover_text_at(self, x: float, y: float) -> str:
        """The name of the lane under the pointer, in the label column (it may be cut there)."""
        if x >= self.label_column_width:
            return ""
        for lane in self.hits.lane_list:
            rect = self.lane_rect(lane.id)
            if rect.top() <= y < rect.bottom():
                return percussion_lane_name(lane)
        return ""


class OffscreenPercussion(PercussionScene, OffscreenSurface):
    """The percussion offscreen (viewer engine)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_percussion(self.offscreen_clock)
