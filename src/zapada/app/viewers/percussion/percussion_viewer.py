"""Percussion viewer: the hits of a percussion part (Latin, orchestral, hand or electronic percussion, docs/formats.md
"Percussion notes") with one lane per instrument, the ones the part has, from top to bottom as `percussion_sounds.toml`
orders them and the unnamed ones ("Percussion 1, 2...") at the bottom.

- Each hit is a block whose size and opacity follow its strength; a muted or closed stroke (a muted conga, a closed
  triangle) is hollow, and the drums of a lane with several (congas, bongos, timbales, toms) carry their number (1 the
  highest).
- The hit that sounds (`struck_positions`, for STRIKE_SECONDS from its start) is lit: full opacity, the glow of what
  sounds (`theme.NOTE_GLOW`) and a mark at the playhead, and so is its lane name; the next hit of each lane carries a
  thin frame in the part color, never the glow, like the roll.
- "1 and 2 and" ruler on top with the beats and measures of the work, like the drums viewer.

It is a GPU scene like the drums: one batch per frame, in its QRhi widget and offscreen with the viewer engine. A drum
kit part also shows here, each piece in its lane; its own viewer is the drums one.

It has 3 modes (`PercussionHits.mode`): the lanes of a whole percussion part (above), the set (the percussion-set group
of the track tree: on the left a drawing of the set made of the detected instruments, arranged as a setup and lit
when each sounds with the strength of the hit, like the pieces of the drum kit) and the strokes (a single
instrument of the set or a kit piece: one row per distinct stroke,
by its sound, articulation and drum, with the drawing of that instrument on the left, lit when it sounds).

Rows: in the lanes and the set modes each row's label carries its instrument's drawing left of its name; in every
mode the person drags a name to move its row (`row_order`, saved per work) and, when the set is split into tracks,
each row has the M and S of its instrument's track (`row_headers.RowHeaders`, on screen only).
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
from zapada.app.ui.gpu import ImageSink, QuadBatch, TextAtlas, frame_rects, premultiplied
from zapada.app.viewers.approach_cues import UPCOMING, ApproachRings, CueSpot, RingTargets, with_rooms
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
from zapada.app.viewers.percussion.percussion_icons import IconImages, lane_levels, set_layout
from zapada.app.viewers.roll_lane import next_positions
from zapada.app.viewers.row_headers import BUTTONS_WIDTH, HeaderRow, RowHeaders, RowHeadersFollower, ordered_rows
from zapada.app.viewers.scrolling_scene import ScrollingCanvas, ScrollingScene
from zapada.app.viewers.time_window import BEATS_PER_MEASURE, count_marks
from zapada.app.viewers.viewer_engine import OffscreenSurface
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.percussion_sounds import PercussionLane, lane_of_note, lane_order, sound_of_note, stroke_of_note

DEFAULT_PERCUSSION_WINDOW_SECONDS = 4.0
# Wide enough for the longest English lane name ("Shakers or tambourine") at 12 px with its margins and the drawing
# of the instrument on its left.
LABEL_COLUMN_WIDTH = 184
LANE_MARGIN = 6
HIT_FILL = 0.66
MAX_HIT_SIZE = 40.0
MIN_HIT_SIZE = 6.0
HOLLOW_ARTICULATIONS = frozenset({"muted", "closed", "pedal"})
GLOW_SPREAD = 4.0
NEXT_FRAME_GAP, NEXT_FRAME_WIDTH = 2.0, 1.5
LANES_MODE = "lanes"
SET_MODE = "set"
STROKES_MODE = "strokes"
# The set mode draws the detected instruments as a percussion setup on the left, like the kit of the drums viewer: its
# width follows the height (up to a share of the width) so that the drawings stay large.
SET_PANEL_MIN_WIDTH = 200.0
SET_PANEL_MAX_SHARE = 0.4
SET_PANEL_ASPECT = 1.3
SET_PANEL_MARGIN = 10.0
# The strokes of a single instrument: its drawing on the left, narrower than a set's.
SOLO_PANEL_MIN_WIDTH = 120.0
SOLO_PANEL_ASPECT = 0.8
SOLO_PANEL_MAX_SHARE = 0.25
# The drawing of each instrument left of its name in the label column, and the gap to the name.
ROW_ICON_SIZE = 22.0
ROW_ICON_GAP = 6.0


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
    mode: str = LANES_MODE

    def __len__(self) -> int:
        return len(self.starts)

    @property
    def lane_ids(self) -> tuple[str, ...]:
        return tuple(lane.id for lane in self.lane_list)


def build_percussion_hits(starts: np.ndarray, pitches: np.ndarray, velocities: np.ndarray,
                          mode: str = LANES_MODE) -> PercussionHits:
    """Puts each note in its lane (zapada.instruments.percussion_sounds): only the lanes the part has. In the strokes
    mode the rows are the distinct strokes (`PercussionStroke`) instead of the lanes."""
    starts = np.asarray(starts, dtype=np.float64)
    pitches = np.asarray(pitches, dtype=np.int32)
    velocities = np.asarray(velocities, dtype=np.int32)
    if mode == STROKES_MODE:
        return _build_stroke_hits(starts, pitches, velocities)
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
        mode=mode,
    )


def _build_stroke_hits(starts: np.ndarray, pitches: np.ndarray, velocities: np.ndarray) -> PercussionHits:
    """The hits with one row per distinct stroke, top to bottom as the lanes are ordered and, within an instrument,
    by drum and then by name of the stroke."""
    strokes = [stroke_of_note(int(pitch)) for pitch in pitches]
    kept = np.array([stroke is not None for stroke in strokes], dtype=bool)
    present = {stroke.id: stroke for stroke in strokes if stroke is not None}
    lane_by_id = {lane.id: lane for lane in (lane_of_note(int(pitch)) for pitch in pitches) if lane is not None}
    rows = sorted(present.values(), key=lambda stroke: (lane_order(lane_by_id[stroke.lane_id]), stroke.drum,
                                                         stroke.articulation, stroke.id))
    position_of = {stroke.id: position for position, stroke in enumerate(rows)}
    order = np.flatnonzero(kept)[np.argsort(starts[kept], kind="stable")]
    return PercussionHits(
        starts=starts[order],
        velocities=velocities[order].astype(np.int16),
        lanes=np.array([position_of[strokes[position].id] for position in order], dtype=np.int16),
        drums=np.zeros(len(order), dtype=np.int8),
        is_hollow=np.array([strokes[position].articulation in HOLLOW_ARTICULATIONS for position in order],
                           dtype=bool),
        lane_list=tuple(rows),
        unknown=int(np.count_nonzero(~kept)),
        mode=STROKES_MODE,
    )


class PercussionScene(ScrollingScene):
    """Percussion lanes with the hits passing the playhead. Not a widget."""

    min_window_seconds = 1.5
    max_window_seconds = 16.0

    @property
    def label_column_width(self) -> float:
        """The names of the lanes and, in the set and the strokes modes, the drawing on their left."""
        return self.label_width() + self.set_panel_width()

    def label_width(self) -> float:
        return LABEL_COLUMN_WIDTH + (BUTTONS_WIDTH if self.row_tracks else 0.0)

    def label_column(self) -> QRectF:
        """The label column, right of the drawing, in widget coordinates."""
        return QRectF(self.set_panel_width(), 0.0, self.label_width(), float(self.height()))

    def has_row_icons(self) -> bool:
        """The lanes of several instruments carry each one's drawing; the strokes of one have it on the left."""
        return self.hits.mode != STROKES_MODE

    def solo_lane(self) -> str:
        """The instrument whose strokes the rows are (strokes mode), or ""."""
        if self.hits.mode != STROKES_MODE or not self.hits.lane_list:
            return ""
        return self.hits.lane_list[0].lane_id

    def set_panel_width(self) -> float:
        """The width of the drawing on the left: the set (set mode) or the single instrument (strokes mode); 0 in the
        lanes of a whole part."""
        if not self.hits.lane_list or self.hits.mode == LANES_MODE:
            return 0.0
        if self.hits.mode == STROKES_MODE:
            wanted = max(SOLO_PANEL_MIN_WIDTH, self.height() * SOLO_PANEL_ASPECT)
            return float(min(wanted, self.width() * SOLO_PANEL_MAX_SHARE))
        wanted = max(SET_PANEL_MIN_WIDTH, self.height() * SET_PANEL_ASPECT)
        return float(min(wanted, self.width() * SET_PANEL_MAX_SHARE))

    def set_instrument_rects(self) -> dict[str, QRectF]:
        """Where each instrument is drawn on the left: the detected ones arranged as a percussion setup, or the single
        one of the strokes."""
        area = QRectF(SET_PANEL_MARGIN, SET_PANEL_MARGIN, self.set_panel_width() - 2 * SET_PANEL_MARGIN,
                      self.height() - 2 * SET_PANEL_MARGIN)
        if self.hits.mode == STROKES_MODE:
            lane_ids = (self.solo_lane(),) if self.solo_lane() else ()
        else:
            lane_ids = self.hits.lane_ids if self.hits.mode == SET_MODE else ()
        return dict(zip(lane_ids, set_layout(len(lane_ids), area), strict=True))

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
        # The drawings of the instruments on the left and those of the rows.
        self.icons = IconImages("percussion.icon")
        self._row_icons = IconImages("percussion.rows")
        # The approach cue of each coming hit over its instrument of the set.
        self.cues = ApproachRings("percussion.set")
        self._cue_targets = RingTargets()
        # The order the person gave the rows (empty: the usual one), the track and the name of each row's instrument
        # when the set is split into tracks.
        self.row_order: tuple[str, ...] = ()
        self.row_tracks: dict[str, str] = {}
        self.row_names: dict[str, str] = {}

    def set_hits(self, hits: PercussionHits) -> None:
        self.hits = hits
        self._refresh_cue_targets()
        self.data_changed()
        self.rows_changed()

    def rows_changed(self) -> None:
        """The rows moved, appeared or went away: on screen the row headers follow (`PercussionWidget`)."""

    def set_row_order(self, order) -> None:
        self.row_order = tuple(order)
        self.update()
        self.rows_changed()

    def set_row_tracks(self, tracks: dict[str, str], names: dict[str, str]) -> None:
        """The track of each row's instrument (only the rows that have one) and its name, the track's."""
        self.row_tracks, self.row_names = dict(tracks), dict(names)
        self.update()
        self.rows_changed()

    def set_fallback_icon(self, icon) -> None:
        """The catalog icon of the part, drawn for an instrument without a drawing of its own."""
        self.icons.fallback = icon
        self.update()

    def ordered_lane_ids(self) -> tuple[str, ...]:
        return ordered_rows(self.hits.lane_ids, self.row_order)

    def header_rows(self) -> tuple[HeaderRow, ...]:
        return tuple(HeaderRow(lane, self.lane_rect(lane), self.row_tracks.get(lane, ""))
                     for lane in self.ordered_lane_ids())

    def _refresh_cue_targets(self) -> None:
        """One target per hit: its instrument of the set, in the color of the part."""
        hits = self.hits
        lane_ids = hits.lane_ids
        places = tuple((lane_ids[int(lane)],) for lane in hits.lanes.tolist())
        self._cue_targets = RingTargets(hits.starts, places, (self.note_color.rgba(),) * len(places))

    def set_measure_times(self, measure_times: np.ndarray) -> None:
        self.measure_times = np.asarray(measure_times, dtype=np.float64)
        self.update()

    def set_note_color(self, color: QColor) -> None:
        self.note_color = QColor(color)
        self._refresh_cue_targets()
        self.update()

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def lane_rect(self, lane: str) -> QRectF | None:
        """The lane of an instrument (None if the part does not have it), in the order the person gave them."""
        lanes = self.ordered_lane_ids()
        if lane not in lanes:
            return None
        top = RULER_HEIGHT + LANE_MARGIN
        height = max(1.0, (self.height() - top - LANE_MARGIN) / len(lanes))
        return QRectF(0.0, top + lanes.index(lane) * height, float(self.width()), height)

    def struck_positions(self, now: float) -> np.ndarray:
        """The hits sounding at `now`: struck less than STRIKE_SECONDS ago, start <= now < start + STRIKE_SECONDS."""
        hits = self.hits
        first = int(np.searchsorted(hits.starts, now - STRIKE_SECONDS, side="right"))
        last = int(np.searchsorted(hits.starts, now, side="right"))
        return np.arange(first, last)

    def struck_lanes(self, now: float) -> frozenset[str]:
        """The lanes with a hit sounding at `now` (lit)."""
        hits = self.hits
        return frozenset(hits.lane_ids[int(lane)] for lane in hits.lanes[self.struck_positions(now)])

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
        self._add_set_panel(batch, renderer, now, ratio)
        self._add_lane_labels(batch, renderer, now, ratio)
        batch.add_rect(0.0, height - 1.0, width, 1.0, theme.GRID_LINE)
        for atlas in (self._labels, self._numbers):
            atlas.register(renderer)

    def _prepare_texts(self, ratio: float) -> None:
        """Adds to the atlas all the texts the frame may use before drawing (see DrumScene._prepare_texts)."""
        for lane in self.hits.lane_list:
            for color in (theme.TEXT, theme.TEXT_MUTED):
                self._labels.entry(self.row_label(lane), color, ratio)
        self._labels.entry(and_label(), theme.TEXT_FAINT, ratio)
        for beat in range(1, BEATS_PER_MEASURE + 1):
            for color in (theme.TEXT, theme.TEXT_MUTED):
                self._labels.entry(str(beat), color, ratio)
        for number in range(1, int(self.hits.drums.max(initial=0)) + 1):
            self._numbers.entry(str(number), theme.ON_ACCENT, ratio)

    def _add_lanes(self, batch: QuadBatch, plot: QRectF) -> None:
        for index, lane in enumerate(self.ordered_lane_ids()):
            rect = self.lane_rect(lane)
            if index % 2 == 0:
                batch.add_rect(plot.left(), rect.top(), plot.width(), rect.height(), LANE_STRIPE)
            batch.add_rect(plot.left(), rect.bottom() - 0.5, plot.width(), 1.0, theme.BORDER)

    def full_row_name(self, lane: PercussionLane) -> str:
        """The row's name: its track's when the instrument has one (a rename shows), else the instrument's."""
        return self.row_names.get(lane.id) or percussion_lane_name(lane)

    def row_label(self, lane: PercussionLane) -> str:
        """The row's name as it fits in the label column (a long one is cut; hovering it shows it whole)."""
        icon_room = ROW_ICON_SIZE + ROW_ICON_GAP if self.has_row_icons() else 0.0
        text_width = LABEL_COLUMN_WIDTH - 2 * theme.SPACE_3 - icon_room
        return self._label_metrics.elidedText(self.full_row_name(lane), Qt.TextElideMode.ElideRight, text_width)

    def lane_levels_at(self, now: float) -> dict[str, float]:
        """The light of each drawing at `now` (0 to 1; the ones that are off are missing): each lane's in the lanes and
        the set modes, the single instrument's in the strokes mode."""
        hits = self.hits
        if hits.mode == STROKES_MODE:
            solo = self.solo_lane()
            levels = lane_levels(hits.starts, hits.velocities, np.zeros(len(hits), dtype=np.int16), (solo,), now)
            return levels if solo else {}
        return lane_levels(hits.starts, hits.velocities, hits.lanes, hits.lane_ids, now)

    def _add_lane_labels(self, batch: QuadBatch, renderer: ImageSink, now: float, ratio: float) -> None:
        struck = self.struck_lanes(now)
        panel = self.set_panel_width()
        levels = self.lane_levels_at(now) if self.has_row_icons() else {}
        for lane in self.hits.lane_list:
            rect = self.lane_rect(lane.id)
            is_struck = lane.id in struck
            if is_struck:
                batch.add_rect(panel, rect.top(), 3.0, rect.height(), self.note_color)
            left = panel + theme.SPACE_3
            if self.has_row_icons():
                size = min(ROW_ICON_SIZE, rect.height() - 2.0)
                if size >= 8.0:
                    area = QRectF(left, rect.center().y() - size / 2, size, size)
                    self._row_icons.add(batch, renderer, lane.id, lane.id, levels.get(lane.id, 0.0), area,
                                        self.note_color, ratio)
                left += ROW_ICON_SIZE + ROW_ICON_GAP
            self._labels.add_text(batch, self.row_label(lane), left, rect.center().y() + 4.0,
                                  theme.TEXT if is_struck else theme.TEXT_MUTED, ratio)

    def _add_set_panel(self, batch: QuadBatch, renderer: ImageSink, now: float, ratio: float) -> None:
        """The drawing of the set: each detected instrument lit at the strength of its last hit."""
        panel = self.set_panel_width()
        if not panel:
            return
        levels = self.lane_levels_at(now)
        areas = self.set_instrument_rects()
        for lane, area in areas.items():
            self.icons.add(batch, renderer, lane, lane, levels.get(lane, 0.0), area, self.note_color, ratio)

        # The ring closes onto the instrument's drawing and is born at most halfway to the next one.
        places = with_rooms({lane: (area.center(), min(area.width(), area.height()) * 0.42)
                             for lane, area in areas.items()})

        def place_of(place: tuple) -> CueSpot | None:
            return places.get(place[0])

        self.cues.paint(batch, renderer, self._cue_targets, place_of, now)
        batch.add_rect(panel - 0.5, 0.0, 1.0, self.height(), theme.BORDER)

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
        if not UPCOMING.is_shown:
            last = min(last, int(np.searchsorted(hits.starts, now, side="right")))
        scales = hit_scale(hits.velocities[first:last])
        alphas = hit_alpha(hits.velocities[first:last])
        coming = set(self.next_hits(now).tolist()) if UPCOMING.is_shown else set()
        struck = set(self.struck_positions(now).tolist())
        lane_ids = hits.lane_ids
        for offset, position in enumerate(range(first, last)):
            rect = self.lane_rect(lane_ids[int(hits.lanes[position])])
            center_y = rect.center().y()
            hit_start = float(hits.starts[position])
            x = plot.left() + (hit_start - start) * seconds_to_x
            size = max(MIN_HIT_SIZE, full_size * float(scales[offset]))
            color = QColor(self.note_color)
            is_struck = position in struck
            color.setAlphaF(1.0 if is_struck else float(alphas[offset]))
            if is_struck:
                glow = size + 2 * GLOW_SPREAD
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
            elif position in coming:
                frame = frame_rects(np.array([[x - size / 2, center_y - size / 2, size, size]]), NEXT_FRAME_GAP,
                                    NEXT_FRAME_WIDTH)
                batch.add_shapes(frame, premultiplied(self.note_color))

    @staticmethod
    def _add_ring(batch: QuadBatch, x: float, y: float, size: float, color: QColor, thickness: float) -> None:
        """A hollow block: the block in the color and the center in the background."""
        inner = max(1.0, size - 2 * thickness)
        batch.add_shapes(np.array([[x - size / 2, y - size / 2, size, size]]), premultiplied(color),
                         radius=min(6.0, size / 3))
        batch.add_shapes(np.array([[x - inner / 2, y - inner / 2, inner, inner]]), premultiplied(theme.BACKGROUND),
                         radius=min(4.0, inner / 3))


class PercussionWidget(PercussionScene, ScrollingCanvas):
    """The percussion in its QRhi widget, with the headers of its rows."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        ScrollingCanvas.__init__(self, parent)
        self._init_percussion(clock)
        self.row_headers = RowHeaders(self)
        self._follower = RowHeadersFollower(self, self.rows_changed)

    def rows_changed(self) -> None:
        self.row_headers.set_rows(self.header_rows(), self.label_column())

    def hover_text_at(self, x: float, y: float) -> str:
        """The name of the lane under the pointer, in the label column (it may be cut there)."""
        if x >= self.label_column_width:
            return ""
        for lane in self.hits.lane_list:
            rect = self.lane_rect(lane.id)
            if rect.top() <= y < rect.bottom():
                return self.full_row_name(lane)
        return ""


class OffscreenPercussion(PercussionScene, OffscreenSurface):
    """The percussion offscreen (viewer engine)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_percussion(self.offscreen_clock)
