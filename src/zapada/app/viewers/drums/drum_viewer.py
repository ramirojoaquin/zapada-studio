"""Drums viewer: the hits of an unpitched part (the GM notes `transcribe-track` writes for the drums,
docs/formats.md) in lanes per piece or on the percussion staff.

- **Lanes**, from top to bottom: crash, ride, hi-hat, toms, snare and kick (`DRUM_LANES`). The strength of the hit is
  the size and the opacity; a soft hit (ghost note, velocity below `GHOST_VELOCITY`) is hollow; the toms carry their
  number (1 is the highest the part has) and the open hi-hat, a circle on top.
- **Staff**: 5 lines with each piece at its `staff_position` (`percussion_pieces.toml`), a cross head for the cymbals
  and a round one for the rest, and the same circle for the open hi-hat.
- **"1 and 2 and" ruler** on top: the beats and their eighths between the measures (`count_marks`), from the measures
  marked by hand or from the tempo map of the work, with 4 beats per measure.
- **Kit** (`drum_kit.py`): the drawing of the drums left of the lanes or the staff, with each piece lit when it sounds;
  it can be hidden (option `kit`).
- **Show pieces**: hidden lanes are not drawn in either mode.
- **Falling** (Notes option): each piece is a column and its hits fall toward the kit, which sits at the bottom,
  instead of passing from right to left; the Scroll mode is the one above.

It is a GPU scene like the tablature: one batch per frame, in its QRhi widget and offscreen with the viewer
engine.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.gpu import ImageSink, QuadBatch, TextAtlas, new_layer, premultiplied
from zapada.app.ui.live_text import translate
from zapada.app.viewers.drums.drum_kit import KIT_HEIGHT, KIT_WIDTH, kit_key, kit_state, paint_kit, velocity_share
from zapada.app.viewers.part_split import FALLING_PART, KIT_WIDTH_PART, PartSplitScene, PartSpot
from zapada.app.viewers.roll_lane import FALLING
from zapada.app.viewers.scrolling_scene import ScrollingCanvas, ScrollingScene
from zapada.app.viewers.time_window import falling_lookahead
from zapada.app.viewers.viewer_engine import OffscreenSurface
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.percussion import LANES, piece_for_gm_note

# Drawn from top to bottom, as a drum score reads (the cymbals on top, the kick at the bottom): the reverse of the kit
# order.
DRUM_LANES = tuple(reversed(LANES))
CYMBAL_LANES = frozenset({"crash", "ride", "hihat"})
DRUM_LAYOUT_LANES = "lanes"
DRUM_LAYOUT_STAFF = "staff"
HIHAT_OPEN_PIECE = "hihat_open"
GHOST_VELOCITY = 45
MIN_HIT_SCALE = 0.45
MIN_HIT_ALPHA = 0.35
# A hit shows lit for this long after it sounds.
STRIKE_SECONDS = 0.12
BEATS_PER_MEASURE = 4
# The eighths ("and") are written only if they fit with this spacing in pixels.
MIN_EIGHTH_SPACING = 18.0
DEFAULT_DRUM_WINDOW_SECONDS = 4.0
LABEL_COLUMN_WIDTH = 84
# The kit goes left of the labels with the proportion of its drawing, without going over this fraction of the width.
KIT_MIN_WIDTH = 120.0
KIT_MAX_SHARE = 0.4
KIT_MAX_DRAGGED_SHARE = 0.6  # what the kit can take of the width or (KIT_MAX_HEIGHT_SHARE) of the height when dragged
KIT_MAX_HEIGHT_SHARE = 0.7
KIT_IMAGE_KEY = "drums.kit"
RULER_HEIGHT = 22
LANE_MARGIN = 6
HIT_FILL = 0.66
GHOST_RING = 2.0
STAFF_STEPS = 16  # from step -3 to 12: the pieces go from -2 (hi-hat pedal) to 11 (crash)
STAFF_LOWEST_STEP = -3
MAX_STAFF_STEP = 12.0
STAFF_HEAD_STEPS = 1.7
LEDGER_STEPS = 3.2
STAFF_LINE_THICKNESS = 1.0
BEAT_LINE = theme.GRID_SOFT
MEASURE_LINE = theme.GRID_STRONG
LANE_STRIPE = theme.GRID_FAINT
# Falling: the kit at the bottom with this share of the height (between a minimum and a maximum), the label band over it
# and the hits with this maximum width.
FALLING_KIT_SHARE = 0.38
FALLING_KIT_MIN_HEIGHT = 110.0
FALLING_KIT_MAX_HEIGHT = 220.0
FALLING_LABEL_STRIP = 22.0
FALLING_HIT_WIDTH = 64.0
FALLING_HIT_FILL = 0.7


def lane_label(lane: str) -> str:
    labels = {
        "crash": lambda: translate("DrumViewer", "Crash"),
        "ride": lambda: translate("DrumViewer", "Ride"),
        "hihat": lambda: translate("DrumViewer", "Hi-hat"),
        "toms": lambda: translate("DrumViewer", "Toms"),
        "snare": lambda: translate("DrumViewer", "Snare"),
        "kick": lambda: translate("DrumViewer", "Kick"),
    }
    return labels[lane]()


def and_label() -> str:
    """The eighth between two beats when counting "1 and 2 and"."""
    return translate("DrumViewer", "&", "the off-beat eighth when counting 1 & 2 &")


@dataclass(frozen=True)
class DrumHits:
    """The hits of a part, sorted by start. `lanes` is the index into `DRUM_LANES`; `tom_numbers`, the number of the
    tom (1 the highest of the part, 0 if it is not a tom). `unknown` counts the notes that belong to no piece."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    velocities: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    lanes: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    staff_positions: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    tom_numbers: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    is_open: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    unknown: int = 0

    def __len__(self) -> int:
        return len(self.starts)


def build_drum_hits(starts: np.ndarray, pitches: np.ndarray, velocities: np.ndarray) -> DrumHits:
    """Puts each GM note in its piece. The toms are numbered by the pitch of their GM note among the ones the part
    has."""
    starts = np.asarray(starts, dtype=np.float64)
    pitches = np.asarray(pitches, dtype=np.int32)
    velocities = np.asarray(velocities, dtype=np.int32)
    pieces = [piece_for_gm_note(int(pitch)) for pitch in pitches]
    kept = np.array([piece is not None for piece in pieces], dtype=bool)
    tom_notes = sorted({int(pitch) for pitch, piece in zip(pitches, pieces, strict=False) if piece is not None
                        and piece.lane == "toms"},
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


def hit_scale(velocities: np.ndarray) -> np.ndarray:
    return MIN_HIT_SCALE + (1.0 - MIN_HIT_SCALE) * velocity_share(velocities)


def hit_alpha(velocities: np.ndarray) -> np.ndarray:
    return MIN_HIT_ALPHA + (1.0 - MIN_HIT_ALPHA) * velocity_share(velocities)


def is_ghost(velocities: np.ndarray) -> np.ndarray:
    values = np.asarray(velocities)
    return (values > 0) & (values < GHOST_VELOCITY)


@dataclass(frozen=True)
class CountMark:
    """A mark of the ruler: its time, its label ("1".."4" or the eighth) and whether it is the first beat of the
    measure."""

    time: float
    beat: int  # 1 to BEATS_PER_MEASURE; 0 is the eighth between beats
    is_downbeat: bool


def count_marks(measure_times: np.ndarray, start: float, end: float,
                beats_per_measure: int = BEATS_PER_MEASURE) -> list[CountMark]:
    """Beats and eighths between `start` and `end`: each measure is split into equal beats and each beat into 2
    eighths. After the last measure it goes on with the length of the last one; before the first there is no ruler."""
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


class DrumScene(ScrollingScene, PartSplitScene):
    """Drum lanes or staff with the hits passing the playhead. Not a widget."""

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
        self.data_changed()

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
        """How the hits pass or fall: "" and Scroll are the lanes or the staff; Falling, columns toward the kit."""
        self.notes_mode = mode
        self.update()

    def is_falling(self) -> bool:
        return self.notes_mode == FALLING

    def lookahead(self) -> float:
        """Seconds of hits seen falling: what in Scroll lies right of the playhead."""
        return falling_lookahead(self.window_seconds)

    def falling_kit_height(self) -> float:
        """The height of the kit at the bottom in Falling (0 if hidden)."""
        if not self.is_kit_visible:
            return 0.0
        share = self.part_shares.get(FALLING_PART)
        if share is not None:
            return min(max(FALLING_KIT_MIN_HEIGHT, self.height() * share), self.height() * KIT_MAX_HEIGHT_SHARE)
        return min(self.height() * 0.5, max(FALLING_KIT_MIN_HEIGHT, min(FALLING_KIT_MAX_HEIGHT,
                                                                         self.height() * FALLING_KIT_SHARE)))

    def part_spot(self) -> PartSpot | None:
        """The boundary of the kit: its top edge in Falling, its right edge (the label column's left) in the lanes."""
        if not self.is_kit_visible:
            return None
        if self.is_falling():
            height = float(self.height())
            lowest = height * (1.0 - KIT_MAX_HEIGHT_SHARE)
            highest = height - FALLING_KIT_MIN_HEIGHT
            if highest <= lowest:
                return None
            return PartSpot(FALLING_PART, Qt.Orientation.Vertical, height - self.falling_kit_height(), lowest, highest,
                            lambda position: (height - position) / height)
        width = float(self.width())
        if width * KIT_MAX_DRAGGED_SHARE <= KIT_MIN_WIDTH:
            return None
        return PartSpot(KIT_WIDTH_PART, Qt.Orientation.Horizontal, self.kit_width(), KIT_MIN_WIDTH,
                        width * KIT_MAX_DRAGGED_SHARE, lambda position: position / width)

    def hit_line_y(self) -> float:
        """Where the hits reach the kit in Falling: over the label band."""
        return max(1.0, self.height() - self.falling_kit_height() - FALLING_LABEL_STRIP)

    def column_rect(self, lane: str) -> QRectF | None:
        """The column of a piece in Falling (None if hidden)."""
        shown = self.shown_lanes()
        if lane not in shown:
            return None
        width = self.width() / len(shown)
        return QRectF(shown.index(lane) * width, 0.0, width, self.hit_line_y())

    def seek_time_at(self, x: float, y: float) -> float | None:
        """The time a click seeks to: by x in Scroll; in Falling, by y above the hit line (higher, later). None where
        a click does not seek."""
        if not self.is_falling():
            return super().seek_time_at(x, y)
        line_y = self.hit_line_y()
        if y > line_y:
            return None
        return self.clock.now() + (line_y - y) / line_y * self.lookahead()

    def kit_width(self) -> float:
        """The width of the drum drawing on the left (0 if hidden): the proportion of its drawing from the height,
        between a minimum and a fraction of the width."""
        if not self.is_kit_visible:
            return 0.0
        share = self.part_shares.get(KIT_WIDTH_PART)
        if share is not None:
            return max(1.0, min(max(KIT_MIN_WIDTH, self.width() * share), self.width() * KIT_MAX_DRAGGED_SHARE))
        return max(1.0, min(max(KIT_MIN_WIDTH, self.height() * KIT_WIDTH / KIT_HEIGHT),
                            self.width() * KIT_MAX_SHARE))

    @property
    def label_column_width(self) -> float:
        """From the left edge to the first lane: the kit and the label column."""
        return self.kit_width() + LABEL_COLUMN_WIDTH

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def shown_lanes(self) -> tuple[str, ...]:
        return tuple(lane for lane in DRUM_LANES if lane not in self.hidden_lanes)

    def lane_rect(self, lane: str) -> QRectF | None:
        """The lane of a piece in lanes mode (None if hidden)."""
        shown = self.shown_lanes()
        if lane not in shown:
            return None
        top = RULER_HEIGHT + LANE_MARGIN
        height = max(1.0, (self.height() - top - LANE_MARGIN) / len(shown))
        return QRectF(0.0, top + shown.index(lane) * height, float(self.width()), height)

    def staff_geometry(self) -> tuple[float, float]:
        """The height of the bottom line of the staff and the distance between a step and the next: the staff with
        all its pieces, centered in the height and with steps of up to `MAX_STAFF_STEP` pixels."""
        top = RULER_HEIGHT + LANE_MARGIN
        available = max(1.0, self.height() - top - LANE_MARGIN)
        step = min(MAX_STAFF_STEP, available / STAFF_STEPS)
        lowest = top + (available + STAFF_STEPS * step) / 2 - step / 2
        return lowest + STAFF_LOWEST_STEP * step, step

    def staff_y(self, position: int) -> float:
        bottom_line, step = self.staff_geometry()
        return bottom_line - position * step

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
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
        # The kit and the label column go on top: the hits already passed hide under them.
        batch.add_rect(0.0, 0.0, plot.left(), height, theme.SURFACE)
        self._add_kit(batch, renderer, now, ratio)
        if self.layout_name == DRUM_LAYOUT_STAFF:
            self._add_staff_labels(batch, ratio)
        else:
            self._add_lane_labels(batch, ratio)
        batch.add_rect(0.0, height - 1.0, width, 1.0, theme.GRID_LINE)
        for atlas in (self._labels, self._numbers):
            atlas.register(renderer)

    def _add_kit(self, batch: QuadBatch, renderer: ImageSink, now: float, ratio: float,
                 area: QRectF | None = None) -> None:
        """The drum drawing with the pieces lit at `now`, on the left or, with `area`, in that place. Painted into an
        image only redone when something changes (the quantized light, the hidden pieces, the color or the size)."""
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

    def _paint_falling(self, batch: QuadBatch, renderer: ImageSink, ratio: float) -> None:
        """Columns per piece with the hits falling toward the kit at the bottom."""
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
        """The beats of the measure as lines falling with the hits."""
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
        """Adds to the atlas all the texts the frame may use before drawing: if the atlas grew mid frame, the texts
        already placed would keep stale coordinates."""
        for lane in DRUM_LANES:
            self._labels.entry(lane_label(lane), theme.TEXT_MUTED, ratio)
        self._labels.entry(translate("DrumViewer", "Drums"), theme.TEXT_MUTED, ratio)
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
        # Percussion clef: 2 thick bars over the 3 middle lines.
        clef_top, clef_bottom = bottom_line - 6 * step, bottom_line - 2 * step
        for offset in (0.0, 7.0):
            batch.add_rect(self.plot_rect().left() - 26.0 + offset, clef_top, 4.0, clef_bottom - clef_top,
                           theme.TEXT_MUTED)
        self._labels.add_text(batch, translate("DrumViewer", "Drums"),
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
        """The ledger lines of a piece outside the staff (the 5 lines are from 0 to 8)."""
        step = self.staff_geometry()[1]
        width = LEDGER_STEPS * step
        ledgers = range(10, position + 1, 2) if position > 8 else range(-2, position - 1, -2)
        for ledger in ledgers:
            batch.add_rect(x - width / 2, self.staff_y(ledger) - STAFF_LINE_THICKNESS / 2, width,
                           STAFF_LINE_THICKNESS, theme.TEXT_FAINT)

    @staticmethod
    def _add_ring(batch: QuadBatch, x: float, y: float, size: float, color: QColor, thickness: float) -> None:
        """A hollow circle: the ring in the color and the center in the background."""
        inner = max(1.0, size - 2 * max(GHOST_RING, thickness))
        batch.add_shapes(np.array([[x - size / 2, y - size / 2, size, size]]), premultiplied(color), radius=size / 2)
        batch.add_shapes(np.array([[x - inner / 2, y - inner / 2, inner, inner]]), premultiplied(theme.BACKGROUND),
                         radius=inner / 2)

    @staticmethod
    def _add_cross(batch: QuadBatch, x: float, y: float, size: float, color: QColor) -> None:
        """The cross head of a cymbal: small squares over the 2 diagonals (a batch does not rotate rectangles)."""
        dots = 7
        dot = max(2.0, size / 5)
        offsets = np.linspace(-size / 2 + dot / 2, size / 2 - dot / 2, dots)
        rects = np.array([[x + offset - dot / 2, y + sign * offset - dot / 2, dot, dot]
                          for sign in (1.0, -1.0) for offset in offsets])
        batch.add_shapes(rects, premultiplied(color), radius=dot / 3)


class DrumWidget(DrumScene, ScrollingCanvas):
    """The drums in their QRhi widget."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        ScrollingCanvas.__init__(self, parent)
        self._init_drums(clock)


class OffscreenDrums(DrumScene, OffscreenSurface):
    """The drums offscreen (viewer engine)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_drums(self.offscreen_clock)
