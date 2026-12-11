"""Canvas of the multitrack view on the GPU: the ruler with the bars, the A-B loop and the chord row,
and below one lane per instrument with its faint waveform and its notes drawn by family.

- **Voice**: small roll, the pitch curve in dots and the lyrics in syllables at the bottom (lead vocals only).
- **Keyboards**: the 2 hands in 2 tones (right in accent, left in light blue).
- **Guitar**: roll, its own chord row on top and the strums (3 or more notes together) as blocks.
- **Bass, winds and strings**: roll in the instrument's range.
- **Drums**: one row per piece with a dot per hit (size by intensity).
- **Lane without notes**: the waveform more visible and its state (queued, transcribing with the progress, failed
  with "Retry", no notes with "Transcribe"). The buttons are drawn here (widgets on top of a QRhi do not show in
  offscreen captures) and are hit-tested by position on click.
- **Play along lane**: warm tint and the "Muted: you play it" label at the top right.

With a part open the canvas becomes a **strip**: a thin ruler and a 15 px row per lane, with the open one
highlighted; a click on a row switches part.

A single batch per frame. The texts are gathered apart and passed to the atlas before drawing them: if the
atlas grows mid-frame, the texts already placed would keep stale coordinates.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QFontMetricsF, QHelpEvent, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QMenu, QToolTip, QWidget

from zapada.app.mixer.multitrack_lanes import LaneContent, LanePaintingMixin
from zapada.app.mixer.recorded_lanes import RecordingProgress
from zapada.app.mixer.section_names import section_text
from zapada.app.ui import theme
from zapada.app.ui.display_format import format_clock
from zapada.app.ui.gpu import QuadBatch, RhiCanvas, TextAtlas, premultiplied
from zapada.app.ui.live_text import translate
from zapada.audio.playback_clock import PlaybackClock
from zapada.structure.document import Section
from zapada.works.annotations import Annotation
from zapada.works.multitrack import ChordSpan, TimeView, snap_to_measure

# Ruler: bars on top and chords below; with a part open, only the bars on a thin ruler.
RULER_BARS_HEIGHT = 22
RULER_CHORDS_HEIGHT = 24
RULER_SECTIONS_HEIGHT = 22
STRIP_RULER_HEIGHT = 20
STRIP_LANE_HEIGHT = 15
# Lane height (the "Lane height" control): on open they share the available height within this range.
MIN_LANE_HEIGHT = 40
MAX_LANE_HEIGHT = 140
FITTED_MIN_LANE_HEIGHT = 56
DEFAULT_LANE_HEIGHT = 56
HANDLE_SIZE = 14.0
HANDLE_GRAB = 7.0
DRAG_THRESHOLD = 3.0
MIN_LOOP_SECONDS = 0.2
# Wheel: one step (120 of angleDelta) is this many pixels of scrolling; Ctrl+wheel zooms in with this factor.
WHEEL_STEP_PIXELS = 60.0
WHEEL_ZOOM_RATE = 0.0015
ZOOM_BUTTON_FACTOR = 1.4
# The zoom buttons zoom in keeping the time still at this point of the width.
ZOOM_ANCHOR = 0.3
MIN_LABEL_SPACING = 22.0
TIME_LABEL_SPACING = 60.0
TIME_LABEL_STEPS = (1, 2, 5, 10, 15, 30, 60, 120)

# Annotations on the ruler: a mark as tall as the bar row with the first words of its text if they fit; a span adds a
# translucent fill. A point is grabbed within ANNOTATION_POINT_WIDTH and drawn thinner.
ANNOTATION_POINT_WIDTH = 7.0
ANNOTATION_MARK_WIDTH = 3.0
ANNOTATION_LABEL_INSET = 6.0
ANNOTATION_LABEL_MAX_WIDTH = 150.0
# The empty chord and section rows ask for their reading with a drawn button (the key reaches `harmony_requested`).
CHORDS_ROW_KEY = "@chords"
SECTIONS_ROW_KEY = "@structure"
HARMONY_ROW_KEYS = (CHORDS_ROW_KEY, SECTIONS_ROW_KEY)
HARMONY_BUTTON_LEFT = 6.0


@dataclass
class _LoopDrag:
    kind: str
    origin_x: float
    origin_time: float
    loop_start: float
    loop_end: float
    is_moved: bool = False


@dataclass
class _BoundaryDrag:
    index: int
    seconds: float


@dataclass
class _PanDrag:
    origin_x: float
    origin_y: float
    view_start: float
    is_moved: bool = False


@dataclass(frozen=True)
class _PendingText:
    atlas: TextAtlas
    text: str
    x: float
    baseline: float
    color: QColor


class MultitrackCanvas(LanePaintingMixin, RhiCanvas):
    """The ruler and the lanes. It emits what the person asks for; the multitrack view sets the state (loop, mix, open
    part)."""

    seek_requested = Signal(float)
    loop_requested = Signal(float, float)
    open_requested = Signal(str)
    recorded_menu_requested = Signal(str, QPoint)  # lane of a recorded track and the global point of the click
    transcribe_requested = Signal(str)
    selection_changed = Signal(str)
    view_changed = Signal()
    section_rename_requested = Signal(int)  # section index
    section_boundary_moved = Signal(int, float)  # boundary index (between section i and i + 1) and its new time
    annotation_requested = Signal(str)
    annotation_add_requested = Signal(float)  # second of the ruler where a new annotation was asked for
    harmony_requested = Signal(str)  # CHORDS_ROW_KEY or SECTIONS_ROW_KEY

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clock = clock
        self.setMouseTracking(True)
        self.setMinimumHeight(STRIP_RULER_HEIGHT + STRIP_LANE_HEIGHT)
        self.time_view = TimeView()
        self.lanes: list[LaneContent] = []
        self.measure_times = np.zeros(0)
        self.measure_numbers = np.zeros(0, dtype=np.int32)
        self.chords: list[ChordSpan] = []
        self.sections: list[Section] = []
        self.loop: tuple[float, float] | None = None
        self.annotations: list[Annotation] = []
        # What an empty row shows while its job runs: the row key and the text with the progress.
        self.harmony_status: dict[str, str] = {}
        self.ruler_menu: QMenu | None = None
        self.audible_tracks: set[str] = set()
        self.mine_track = ""
        self.mine_guide_percent: int | None = None
        self.selected_track = ""
        # What is being recorded, for the live waveform of its lane.
        self.recording: RecordingProgress | None = None
        self.open_track = ""
        self.is_strip = False
        self.lane_height = DEFAULT_LANE_HEIGHT
        self.scroll_y = 0.0
        # Follow playhead: while playing, the time window moves so the playhead does not leave the view.
        self.is_following = True
        self._loop_drag: _LoopDrag | None = None
        self._pan_drag: _PanDrag | None = None
        self._boundary_drag: _BoundaryDrag | None = None
        self._buttons: list[tuple[QRectF, str]] = []
        self._texts: list[_PendingText] = []
        self._small = TextAtlas(theme.ui_font(10), "multitrack.small")
        self._small_bold = TextAtlas(theme.ui_font(10, QFont.Weight.DemiBold), "multitrack.small-bold")
        self._state = TextAtlas(theme.ui_font(12), "multitrack.state")
        self._button = TextAtlas(theme.ui_font(12, QFont.Weight.Medium), "multitrack.button")
        self._bars = TextAtlas(theme.tabular_font(11), "multitrack.bars")
        self._chord = TextAtlas(theme.display_font(12, QFont.Weight.DemiBold), "multitrack.chords")
        self._atlases = (self._small, self._small_bold, self._state, self._button, self._bars, self._chord)
        self._metrics = {atlas.key: QFontMetricsF(atlas.font) for atlas in self._atlases}
        self._text_widths: dict[tuple[str, str], float] = {}

    # Geometry --------------------------------------------------------------------------------------------------

    def ruler_height(self) -> int:
        if self.is_strip:
            return STRIP_RULER_HEIGHT
        return RULER_BARS_HEIGHT + self.chords_row_height() + self.sections_row_height()

    def chords_row_height(self) -> int:
        return 0 if self.is_strip or not self.lanes else RULER_CHORDS_HEIGHT

    def sections_row_height(self) -> int:
        return 0 if self.is_strip or not self.lanes else RULER_SECTIONS_HEIGHT

    def sections_top(self) -> float:
        return float(RULER_BARS_HEIGHT + self.chords_row_height())

    def row_height(self) -> int:
        return STRIP_LANE_HEIGHT if self.is_strip else self.lane_height

    def lanes_height(self) -> int:
        return len(self.lanes) * self.row_height()

    def max_scroll(self) -> float:
        return float(max(0, self.lanes_height() - (self.height() - self.ruler_height())))

    def set_scroll(self, offset: float) -> None:
        offset = min(max(0.0, offset), self.max_scroll())
        if offset != self.scroll_y:
            self.scroll_y = offset
            self.view_changed.emit()
            self.update()

    def lane_top(self, position: int) -> float:
        return self.ruler_height() + position * self.row_height() - self.scroll_y

    def lane_at(self, y: float) -> int:
        """Position of the lane under `y`, or -1 on the ruler or below the last one."""
        if y < self.ruler_height():
            return -1
        position = int((y - self.ruler_height() + self.scroll_y) // self.row_height())
        return position if 0 <= position < len(self.lanes) else -1

    def x_of(self, time: float) -> float:
        return self.time_view.x_of(time, self.width())

    def time_at(self, x: float) -> float:
        return self.time_view.time_at(x, self.width())

    def zoom(self, factor: float, x: float | None = None) -> None:
        anchor = self.width() * ZOOM_ANCHOR if x is None else x
        self.time_view.zoom_at(factor, anchor, self.width())
        self.view_changed.emit()
        self.update()

    def pan(self, seconds: float) -> None:
        self.time_view.scroll(seconds)
        self.view_changed.emit()
        self.update()

    # Dibujo ----------------------------------------------------------------------------------------------------

    def describe_state(self) -> str:
        return (f"carriles={len(self.lanes)} ventana={self.time_view.start:.2f}+{self.time_view.shown_seconds():.2f}"
                f" franja={self.is_strip} alto={self.lane_height}")

    def clear_color(self) -> QColor:
        return theme.SURFACE

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        ratio = self.devicePixelRatioF()
        width, height = float(self.width()), float(self.height())
        now = self.clock.now()
        is_dragging = self._pan_drag is not None and self._pan_drag.is_moved
        if self.is_following and self.clock.is_playing and not is_dragging and self.time_view.follow(now):
            self.view_changed.emit()
        self._texts = []
        self._buttons = []
        lanes_batch = QuadBatch()
        for position, lane in enumerate(self.lanes):
            top = self.lane_top(position)
            if top + self.row_height() <= self.ruler_height() or top >= height:
                continue
            self._add_lane(lanes_batch, lane, position, QRectF(0.0, top, width, self.row_height() - 1), now)
        lane_texts = self._texts
        self._texts = []
        overlay = QuadBatch()
        lanes_area = QRectF(0.0, self.ruler_height(), width,
                            min(height - self.ruler_height(), self.lanes_height() - self.scroll_y))
        self._add_loop(overlay, lanes_area, theme.LANE_LOOP_FILL)
        self._add_playhead(overlay, lanes_area, now)
        ruler = QuadBatch()
        self._add_ruler(ruler, width, now)
        ruler_texts = self._texts
        self._prepare_texts([*lane_texts, *ruler_texts], ratio)
        batch.extend(lanes_batch)
        self._add_texts(batch, lane_texts, ratio)
        batch.extend(overlay)
        batch.extend(ruler)
        self._add_texts(batch, ruler_texts, ratio)
        self._add_ruler_playhead(batch, now)
        for atlas in self._atlases:
            atlas.register(renderer)

    def _prepare_texts(self, texts: list[_PendingText], ratio: float) -> None:
        """Passes the frame's texts to the atlas; if the atlas was cleared midway, passes them again."""
        for _attempt in range(2):
            versions = [atlas.version for atlas in self._atlases]
            for pending in texts:
                pending.atlas.entry(pending.text, pending.color, ratio)
            if versions == [atlas.version for atlas in self._atlases]:
                return

    def _add_texts(self, batch: QuadBatch, texts: list[_PendingText], ratio: float) -> None:
        for pending in texts:
            pending.atlas.add_text(batch, pending.text, pending.x, pending.baseline, pending.color, ratio)

    def _text(self, atlas: TextAtlas, text: str, x: float, baseline: float, color: QColor) -> None:
        self._texts.append(_PendingText(atlas, text, x, baseline, color))

    def _centered_baseline(self, atlas: TextAtlas, middle: float) -> float:
        metrics = self._metrics[atlas.key]
        return middle + (metrics.ascent() - metrics.descent()) / 2

    def _text_width(self, atlas: TextAtlas, text: str) -> float:
        """Text width, measured once per font and text (syllables, chords and bars repeat every frame)."""
        key = (atlas.key, text)
        width = self._text_widths.get(key)
        if width is None:
            width = self._text_widths[key] = self._metrics[atlas.key].horizontalAdvance(text)
        return width

    def _visible_window(self, margin: float = 0.0) -> tuple[float, float]:
        start = self.time_view.start
        return start - margin, start + self.time_view.shown_seconds()

    def _add_chord_names(self, chords: list[ChordSpan], rect: QRectF, now: float, atlas: TextAtlas,
                         has_cells: bool, batch: QuadBatch | None) -> None:
        start, end = self._visible_window(margin=8.0)
        baseline = self._centered_baseline(atlas, rect.y() + rect.height() / 2 + 0.5)
        last_end = -np.inf
        view_start, scale = self.time_view.start, self.width() / self.time_view.shown_seconds()
        cells: list[tuple[float, float, float, float]] = []
        cell_colors: list[tuple[float, float, float, float]] = []
        for position, chord in enumerate(chords):
            if chord.end < start:
                continue
            if chord.start > end:
                break
            x0, x1 = (chord.start - view_start) * scale, (chord.end - view_start) * scale
            is_current = chord.start <= now < chord.end
            if has_cells:
                left, right = max(rect.x(), x0), min(rect.right(), x1)
                fill = theme.CHORD_CELL_CURRENT if is_current else (theme.CHORD_CELL_ODD if position % 2
                                                                    else theme.CHORD_CELL)
                if right - left > 2:
                    cells.append((left + 1.0, rect.y() + 2.0, right - left - 2.0, rect.height() - 4.0))
                    cell_colors.append(premultiplied(fill))
            label = chord.symbol.replace("(no5)", "")
            width = self._text_width(atlas, label)
            x = max(rect.x() + 4.0, x0 + 5.0)
            if x < last_end + 6 or (x + width > x1 + 30 and x1 - x0 < width * 0.6):
                continue
            color = theme.ACCENT_TEXT if is_current else (theme.TEXT if has_cells else theme.TEXT_MUTED)
            self._text(atlas, label, x, baseline, color)
            last_end = x + width
        if cells and batch is not None:
            batch.add_shapes(np.array(cells), np.array(cell_colors, dtype=np.float32))

    def _add_loop(self, batch: QuadBatch, rect: QRectF, fill: QColor) -> None:
        loop = self._shown_loop()
        if loop is None:
            return
        x0, x1 = self.x_of(loop[0]), self.x_of(loop[1])
        if x1 < rect.x() or x0 > rect.right():
            return
        left, right = max(rect.x(), x0), min(rect.right(), x1)
        batch.add_rect(left, rect.y(), right - left, rect.height(), fill)
        if x0 >= rect.x():
            batch.add_rect(x0, rect.y(), 1.0, rect.height(), theme.LOOP_EDGE)
        if x1 <= rect.right():
            batch.add_rect(x1 - 1.0, rect.y(), 1.0, rect.height(), theme.LOOP_EDGE)

    def _annotation_span(self, annotation: Annotation) -> tuple[float, float]:
        left = self.x_of(annotation.start)
        if annotation.is_range:
            return left, max(self.x_of(annotation.end), left + ANNOTATION_POINT_WIDTH)
        return left - ANNOTATION_POINT_WIDTH / 2, left + ANNOTATION_POINT_WIDTH / 2

    def _annotation_label(self, annotation: Annotation, left: float, right: float, next_left: float) -> str:
        """The first words of the text that fit next to the mark (with "…" if there are more); empty if not even the
        first fits. A span uses its width; a point, up to the next mark."""
        available = right - left if annotation.is_range else min(next_left - left, ANNOTATION_LABEL_MAX_WIDTH)
        available -= ANNOTATION_LABEL_INSET + 4.0
        words = annotation.text.split()
        label = ""
        for count in range(1, len(words) + 1):
            candidate = " ".join(words[:count])
            if self._text_width(self._small, candidate) > available:
                break
            label = candidate
        if label and label != " ".join(words) and self._text_width(self._small, f"{label}…") <= available:
            label = f"{label}…"
        return label

    def _annotation_marks(self) -> list[tuple[Annotation, float, float, str]]:
        """Each visible annotation with its left and right edges in pixels and the text shown for it (no text on the
        thin ruler of the strip)."""
        ordered = sorted(self.annotations, key=lambda annotation: annotation.start)
        marks = []
        for position, annotation in enumerate(ordered):
            left, right = self._annotation_span(annotation)
            if right < 0.0 or left > self.width():
                continue
            next_left = self._annotation_span(ordered[position + 1])[0] if position + 1 < len(ordered) else np.inf
            label = "" if self.is_strip else self._annotation_label(annotation, left, right, next_left)
            marks.append((annotation, left, right, label))
        return marks

    def _add_annotations(self, batch: QuadBatch, rect: QRectF) -> None:
        height = rect.height() - 1.0
        baseline = self._centered_baseline(self._small, rect.y() + height / 2 + 0.5)
        for annotation, left, right, label in self._annotation_marks():
            if annotation.is_range:
                batch.add_rect(left, rect.y(), right - left, height, theme.ANNOTATION_FILL)
                batch.add_rect(left, rect.y(), ANNOTATION_MARK_WIDTH, height, theme.ANNOTATION)
            else:
                batch.add_rect((left + right - ANNOTATION_MARK_WIDTH) / 2, rect.y(), ANNOTATION_MARK_WIDTH, height,
                               theme.ANNOTATION)
            if label:
                x = (left if annotation.is_range else right - 4.0) + ANNOTATION_LABEL_INSET
                batch.add_rect(x - 3.0, rect.y() + 3.0, self._text_width(self._small, label) + 6.0, height - 6.0,
                               theme.SURFACE)
                self._text(self._small, label, x, baseline, theme.TEXT)

    def annotation_at(self, point: QPointF) -> str:
        """The id of the annotation under the point of the bar row ("" if there is none)."""
        bars_bottom = float(STRIP_RULER_HEIGHT if self.is_strip else RULER_BARS_HEIGHT)
        if not 0.0 <= point.y() < bars_bottom:
            return ""
        for annotation, left, right, _label in reversed(self._annotation_marks()):
            if left <= point.x() <= right:
                return annotation.id
        return ""

    def annotation_tooltip_at(self, point: QPointF) -> str:
        """The text of the annotation under the point with its author on another line; empty if there is none."""
        annotation_id = self.annotation_at(point)
        annotation = next((found for found in self.annotations if found.id == annotation_id), None)
        if annotation is None:
            return ""
        return f"{annotation.text}\n{annotation.author}" if annotation.author else annotation.text

    def _add_playhead(self, batch: QuadBatch, rect: QRectF, now: float) -> None:
        x = self.x_of(now)
        if rect.x() - 2 <= x <= rect.right() + 2:
            batch.add_rect(round(x) - 0.75, rect.y(), 1.5, rect.height(), theme.PLAYHEAD)

    def _add_ruler_playhead(self, batch: QuadBatch, now: float) -> None:
        x = self.x_of(now)
        if not -2 <= x <= self.width() + 2:
            return
        batch.add_rect(round(x) - 0.75, 0.0, 1.5, float(self.ruler_height()), theme.PLAYHEAD)
        if not self.is_strip:
            batch.add_rect(round(x) - 4.0, RULER_BARS_HEIGHT - 6.0, 8.0, 6.0, theme.PLAYHEAD, radius=2.0)

    def _add_ruler(self, batch: QuadBatch, width: float, now: float) -> None:
        bars_height = float(STRIP_RULER_HEIGHT if self.is_strip else RULER_BARS_HEIGHT)
        batch.add_rect(0.0, 0.0, width, float(self.ruler_height()), theme.SURFACE)
        bars = QRectF(0.0, 0.0, width, bars_height)
        if len(self.measure_times):
            self._add_bars(batch, bars)
        else:
            self._add_time_marks(batch, bars)
        batch.add_rect(0.0, bars_height - 1.0, width, 1.0, theme.BORDER)
        self._add_loop(batch, bars, theme.LOOP_FILL)
        self._add_annotations(batch, bars)
        if not self.is_strip:
            self._add_loop_handles(batch, bars)
        if self.chords_row_height() > 0:
            chords = QRectF(0.0, bars_height, width, float(RULER_CHORDS_HEIGHT))
            batch.add_rect(0.0, chords.y(), width, chords.height(), theme.BACKGROUND)
            if self.chords:
                self._add_chord_names(self.chords, chords, now, self._chord, has_cells=True, batch=batch)
            else:
                self._add_empty_harmony_row(batch, chords, CHORDS_ROW_KEY,
                                            translate("Multitrack", "Read chords from the audio"))
            batch.add_rect(0.0, chords.y(), width, 1.0, theme.BORDER)
        if self.sections_row_height() > 0:
            sections = QRectF(0.0, self.sections_top(), width, float(RULER_SECTIONS_HEIGHT))
            if self.sections:
                self._add_sections(batch, sections)
            else:
                batch.add_rect(0.0, sections.y(), width, sections.height(), theme.BACKGROUND)
                self._add_empty_harmony_row(batch, sections, SECTIONS_ROW_KEY,
                                            translate("Multitrack", "Find the sections"))
                batch.add_rect(0.0, sections.y(), width, 1.0, theme.BORDER)
        batch.add_rect(0.0, self.ruler_height() - 1.0, width, 1.0, theme.BORDER)

    def _add_empty_harmony_row(self, batch: QuadBatch, rect: QRectF, key: str, action: str) -> None:
        """A chord or section row without data: the button to ask for it or, while its job runs, the progress."""
        middle = rect.y() + rect.height() / 2
        status = self.harmony_status.get(key, "")
        if status:
            self._text(self._state, status, HARMONY_BUTTON_LEFT + 2.0,
                       self._centered_baseline(self._state, middle + 0.5), theme.TEXT_MUTED)
            return
        self._add_button(batch, f"+ {action}", HARMONY_BUTTON_LEFT, middle, key, height=rect.height() - 4.0)

    def _add_sections(self, batch: QuadBatch, rect: QRectF) -> None:
        """The section row: one cell per section (the color is its group's) with its name; the boundary being dragged
        goes where the pointer is."""
        batch.add_rect(0.0, rect.y(), rect.width(), rect.height(), theme.BACKGROUND)
        baseline = self._centered_baseline(self._small_bold, rect.y() + rect.height() / 2 + 0.5)
        groups = list(dict.fromkeys(section.group for section in self.sections))
        starts, ends = self._section_edges()
        for section, start, end in zip(self.sections, starts, ends, strict=True):
            x0, x1 = self.x_of(start), self.x_of(end)
            if x1 < rect.x() or x0 > rect.right():
                continue
            left, right = max(rect.x(), x0), min(rect.right(), x1)
            # Sections that sound alike (same group letter) share a color, handed out in order of appearance.
            color = theme.SECTION_COLORS[groups.index(section.group) % len(theme.SECTION_COLORS)]
            batch.add_rect(left + 1.0, rect.y() + 2.0, right - left - 2.0, rect.height() - 4.0, color)
            label = section_text(section)
            if right - left > self._text_width(self._small_bold, label) + 8.0:
                self._text(self._small_bold, label, left + 5.0, baseline, theme.TEXT)
        batch.add_rect(0.0, rect.y(), rect.width(), 1.0, theme.BORDER)

    def _section_edges(self) -> tuple[list[float], list[float]]:
        """Start and end of each section; with a boundary being dragged, that boundary goes where the pointer is."""
        starts = [section.start for section in self.sections]
        ends = [section.end for section in self.sections]
        if self._boundary_drag is not None:
            index = self._boundary_drag.index
            ends[index] = starts[index + 1] = self._boundary_drag.seconds
        return starts, ends

    def _add_bars(self, batch: QuadBatch, rect: QRectF) -> None:
        start, end = self._visible_window(margin=2.0)
        inset = 4.0 if self.is_strip else 2.0
        baseline = self._centered_baseline(self._bars, rect.height() / 2 - (0.0 if self.is_strip else 1.0))
        last_label = -np.inf
        visible = np.flatnonzero((self.measure_times >= start) & (self.measure_times <= end))
        xs = np.round((self.measure_times[visible] - self.time_view.start) / self.time_view.shown_seconds()
                      * self.width()) + 0.5
        lines = np.column_stack([xs, np.full(len(xs), rect.y() + inset), np.ones(len(xs)),
                                 np.full(len(xs), rect.height() - inset)])
        batch.add_shapes(lines, premultiplied(theme.DOWNBEAT_COLOR))
        covered = [(left,
                    right + self._text_width(self._small, label) + ANNOTATION_LABEL_INSET + 6.0 if label else right)
                   for _annotation, left, right, label in self._annotation_marks()]
        for position, x in zip(visible.tolist(), xs.tolist(), strict=False):
            if x - last_label > MIN_LABEL_SPACING and not any(left - 4.0 <= x <= right for left, right in covered):
                number = int(self.measure_numbers[position]) if position < len(self.measure_numbers) else position + 1
                self._text(self._bars, str(number), x + 4.0, baseline, theme.TEXT_MUTED)
                last_label = x

    def _add_time_marks(self, batch: QuadBatch, rect: QRectF) -> None:
        """Without bars, the ruler marks the time every so many seconds as fit with their label."""
        seconds_per_pixel = self.time_view.shown_seconds() / max(1.0, rect.width())
        step = next((step for step in TIME_LABEL_STEPS if step / seconds_per_pixel >= TIME_LABEL_SPACING),
                    TIME_LABEL_STEPS[-1])
        start, end = self._visible_window()
        baseline = self._centered_baseline(self._bars, rect.height() / 2)
        for mark in np.arange(np.ceil(start / step) * step, end + step, step):
            x = round(self.x_of(float(mark))) + 0.5
            batch.add_rect(x, rect.height() - 6.0, 1.0, 6.0, theme.BORDER_STRONG)
            self._text(self._bars, format_clock(float(mark)), x + 4.0, baseline, theme.TEXT_FAINT)

    def _add_loop_handles(self, batch: QuadBatch, rect: QRectF) -> None:
        loop = self._shown_loop()
        if loop is None:
            return
        baseline = self._centered_baseline(self._small_bold, rect.y() + 3.0 + HANDLE_SIZE / 2)
        for label, time, is_start in (("A", loop[0], True), ("B", loop[1], False)):
            x = self.x_of(time)
            if x < -10 or x > rect.width() + 10:
                continue
            left = x if is_start else x - HANDLE_SIZE
            batch.add_rect(left, rect.y() + 3.0, HANDLE_SIZE, HANDLE_SIZE, theme.ACCENT, radius=3.0)
            self._text(self._small_bold, label, left + 4.0, baseline, theme.ON_ACCENT)

    def _shown_loop(self) -> tuple[float, float] | None:
        drag = self._loop_drag
        if drag is not None and drag.is_moved:
            return drag.loop_start, drag.loop_end
        return self.loop

    # Interaction -----------------------------------------------------------------------------------------------

    def button_at(self, point: QPointF) -> str:
        """The track of the Transcribe or Retry button under the point, empty if there is none."""
        for rect, track in self._buttons:
            if rect.contains(point):
                return track
        return ""

    def button_rects(self) -> list[tuple[QRectF, str]]:
        """The buttons drawn in the last frame (for the tests and accessibility)."""
        return list(self._buttons)

    def _is_in_chord_row(self, y: float) -> bool:
        return self.chords_row_height() > 0 and RULER_BARS_HEIGHT <= y < self.sections_top()

    def _is_in_sections_row(self, y: float) -> bool:
        return self.sections_row_height() > 0 and self.sections_top() <= y < self.ruler_height()

    def section_index_at(self, time: float) -> int:
        return next((index for index, section in enumerate(self.sections) if section.start <= time < section.end), -1)

    def boundary_index_at(self, x: float) -> int:
        """The boundary between 2 sections less than HANDLE_GRAB pixels from `x`; -1 if there is none."""
        for index, section in enumerate(self.sections[:-1]):
            if abs(self.x_of(section.end) - x) < HANDLE_GRAB:
                return index
        return -1

    def _loop_part_at(self, x: float) -> str:
        if self.loop is None:
            return ""
        start_x, end_x = self.x_of(self.loop[0]), self.x_of(self.loop[1])
        if abs(x - start_x) < HANDLE_GRAB:
            return "start"
        if abs(x - end_x) < HANDLE_GRAB:
            return "end"
        if start_x < x < end_x:
            return "move"
        return ""

    def _snapped(self, time: float, modifiers: Qt.KeyboardModifier) -> float:
        duration = self.time_view.duration
        time = min(max(0.0, time), duration)
        if modifiers & Qt.KeyboardModifier.AltModifier:
            return time
        return snap_to_measure(time, self.measure_times)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        point = event.position()
        track = self.button_at(point)
        if track:
            (self.harmony_requested if track in HARMONY_ROW_KEYS else self.transcribe_requested).emit(track)
            return
        if point.y() < self.ruler_height():
            time = self.time_at(point.x())
            annotation_id = self.annotation_at(point)
            if annotation_id and self._loop_part_at(point.x()) not in ("start", "end"):
                self.annotation_requested.emit(annotation_id)
                return
            if self._is_in_sections_row(point.y()):
                boundary = self.boundary_index_at(point.x())
                if boundary >= 0:
                    self._boundary_drag = _BoundaryDrag(boundary, self.sections[boundary].end)
                    return
                section = self.section_index_at(time)
                if section >= 0:
                    self.loop_requested.emit(self.sections[section].start, self.sections[section].end)
                return
            if self._is_in_chord_row(point.y()):
                chord = next((chord for chord in self.chords if chord.start <= time < chord.end), None)
                self.seek_requested.emit(chord.start if chord is not None else time)
                return
            kind = self._loop_part_at(point.x()) or "new"
            start, end = self.loop if self.loop is not None else (time, time)
            self._loop_drag = _LoopDrag(kind, point.x(), time, start, end)
            return
        self._pan_drag = _PanDrag(point.x(), point.y(), self.time_view.start)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """The right click (and the Menu key) on the ruler offers to add an annotation at that instant; on a recorded
        lane it asks for the menu of that track. It only goes through this event: the right click of a real mouse
        also delivers a QContextMenuEvent and would open the menu twice."""
        if self.is_strip:
            super().contextMenuEvent(event)
            return
        if event.pos().y() >= self.ruler_height():
            position = self.lane_at(event.pos().y())
            lane = self.lanes[position] if position >= 0 else None
            if lane is not None and lane.recorded is not None:
                self.recorded_menu_requested.emit(lane.track, event.globalPos())
                event.accept()
            else:
                super().contextMenuEvent(event)
            return
        self._show_ruler_menu(QPointF(event.pos()), event.globalPos())
        event.accept()

    def _show_ruler_menu(self, point: QPointF, global_point: QPoint) -> None:
        """Ruler menu: add an annotation at the instant of the point (snapped to the bar)."""
        time = self._snapped(self.time_at(point.x()), Qt.KeyboardModifier.NoModifier)
        menu = QMenu(self)
        action = menu.addAction(translate("Multitrack", "Add an annotation here"))
        action.triggered.connect(lambda: self.annotation_add_requested.emit(time))
        menu.aboutToHide.connect(menu.deleteLater)
        self.ruler_menu = menu
        menu.popup(global_point)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            text = self.annotation_tooltip_at(QPointF(event.pos()))
            if text:
                QToolTip.showText(event.globalPos(), text, self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        point = event.position()
        if self._boundary_drag is not None:
            self._boundary_drag.seconds = self._snapped(self.time_at(point.x()), event.modifiers())
            self.update()
            return
        if self._loop_drag is not None:
            self._drag_loop(self._loop_drag, point.x(), event.modifiers())
            return
        if self._pan_drag is not None:
            drag = self._pan_drag
            if abs(point.x() - drag.origin_x) > DRAG_THRESHOLD:
                drag.is_moved = True
            if drag.is_moved:
                seconds_per_pixel = self.time_view.shown_seconds() / max(1, self.width())
                self.time_view.start = self.time_view.clamp_start(
                    drag.view_start - (point.x() - drag.origin_x) * seconds_per_pixel)
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.view_changed.emit()
                self.update()
            return
        self.setCursor(self._cursor_at(point))

    def _cursor_at(self, point: QPointF) -> Qt.CursorShape:
        if self.button_at(point):
            return Qt.CursorShape.PointingHandCursor
        if point.y() >= self.ruler_height():
            return Qt.CursorShape.PointingHandCursor if self.is_strip else Qt.CursorShape.ArrowCursor
        if self._is_in_sections_row(point.y()):
            return (Qt.CursorShape.SizeHorCursor if self.boundary_index_at(point.x()) >= 0
                    else Qt.CursorShape.PointingHandCursor)
        if self._is_in_chord_row(point.y()):
            return Qt.CursorShape.PointingHandCursor
        if self.annotation_at(point):
            return Qt.CursorShape.PointingHandCursor
        part = self._loop_part_at(point.x())
        if part in ("start", "end"):
            return Qt.CursorShape.SizeHorCursor
        return Qt.CursorShape.OpenHandCursor if part == "move" else Qt.CursorShape.CrossCursor

    def _drag_loop(self, drag: _LoopDrag, x: float, modifiers: Qt.KeyboardModifier) -> None:
        if not drag.is_moved and abs(x - drag.origin_x) < DRAG_THRESHOLD:
            return
        drag.is_moved = True
        time = self._snapped(self.time_at(x), modifiers)
        loop = self.loop
        if drag.kind == "start" and loop is not None:
            drag.loop_start, drag.loop_end = min(time, loop[1] - MIN_LOOP_SECONDS), loop[1]
        elif drag.kind == "end" and loop is not None:
            drag.loop_start, drag.loop_end = loop[0], max(time, loop[0] + MIN_LOOP_SECONDS)
        elif drag.kind == "move" and loop is not None:
            length = loop[1] - loop[0]
            start = self._snapped(loop[0] + self.time_at(x) - drag.origin_time, modifiers)
            start = min(max(0.0, start), max(0.0, self.time_view.duration - length))
            drag.loop_start, drag.loop_end = start, start + length
        else:
            origin = self._snapped(drag.origin_time, modifiers)
            drag.loop_start, drag.loop_end = min(origin, time), max(origin, time)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        point = event.position()
        boundary_drag, self._boundary_drag = self._boundary_drag, None
        if boundary_drag is not None:
            self.section_boundary_moved.emit(boundary_drag.index, boundary_drag.seconds)
            self.update()
            return
        loop_drag, self._loop_drag = self._loop_drag, None
        if loop_drag is not None:
            self._drag_loop(loop_drag, point.x(), event.modifiers())
            if loop_drag.is_moved and loop_drag.loop_end - loop_drag.loop_start >= MIN_LOOP_SECONDS:
                self.loop_requested.emit(loop_drag.loop_start, loop_drag.loop_end)
            elif not loop_drag.is_moved and loop_drag.kind in ("new", "move"):
                self.seek_requested.emit(self.time_at(point.x()))
            self.update()
            return
        pan_drag, self._pan_drag = self._pan_drag, None
        if pan_drag is None:
            return
        self.setCursor(self._cursor_at(point))
        if pan_drag.is_moved:
            return
        position = self.lane_at(pan_drag.origin_y)
        track = self.lanes[position].track if position >= 0 else ""
        if self.is_strip:
            if track:
                self.open_requested.emit(track)
            return
        if track and track != self.selected_track:
            self.selected_track = track
            self.selection_changed.emit(track)
        self.seek_requested.emit(self.time_at(pan_drag.origin_x))

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self.is_strip:
            return
        point = event.position()
        if self.button_at(point):
            return
        if self._is_in_sections_row(point.y()):
            section = self.section_index_at(self.time_at(point.x()))
            if section >= 0:
                self.section_rename_requested.emit(section)
            return
        position = self.lane_at(point.y())
        if position >= 0:
            self.open_requested.emit(self.lanes[position].track)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.pixelDelta()
        angle = event.angleDelta()
        vertical = delta.y() if not delta.isNull() else angle.y() / 120 * WHEEL_STEP_PIXELS
        horizontal = delta.x() if not delta.isNull() else angle.x() / 120 * WHEEL_STEP_PIXELS
        modifiers = event.modifiers()
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            self.zoom(float(np.exp(angle.y() * WHEEL_ZOOM_RATE)), event.position().x())
        elif modifiers & Qt.KeyboardModifier.ShiftModifier or abs(horizontal) > abs(vertical):
            pixels = vertical if modifiers & Qt.KeyboardModifier.ShiftModifier else horizontal
            self.pan(-pixels * self.time_view.shown_seconds() / max(1, self.width()))
        else:
            self.set_scroll(self.scroll_y - vertical)
        event.accept()

