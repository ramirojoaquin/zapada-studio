"""Roll of an instrument viewer: replaces the time lane with the notes in a small piano roll, in its 2
versions, Scroll (horizontal, time runs to the left) and Falling (the notes fall toward the instrument panel). It meets
the lane interface of `time_lane` (`set_notes`, `preferred_height`, `paint`, `time_at_x`) and adds `time_at_point`,
because in Falling time runs vertically.

The roll knows nothing of instruments: it receives `RollNotes` (start, end, pitch and line of each note, and the
fingering of each one) that each viewer builds. It has its own pitch axis, a small keyboard with the note names on the
edge, bounded to the range of the part plus a margin. A section with N lines is a single roll with N tones of the part
color, not N rolls, with the name of each line in a legend.

In Scroll each note is a block as long as it lasts, at the height of its pitch, with its fingering written inside
(valves, slide position, hole, button, fret) and its name beside it; rests are empty space. Behind the notes, the bars
and beats of the work and the lines of the treble and bass staves; the playhead is marked "Now", what was played is
dimmed, what sounds carries the glow (`theme.NOTE_GLOW`, the same light of what sounds as in the other viewers) and the
next note of each line a thin frame in its own tone, never the glow: a note is lit only while it sounds. The layout
is pure functions (`pitch_top`, `time_x`, `block_rects`, `label_x`, `name_x`, `edge_label_pitches`, `next_positions`,
`note_at`, `time_alphas`) so it can be tested without drawing.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QLocale, QRectF
from PySide6.QtGui import QColor, QFont

from zapada.app.ui import theme
from zapada.app.ui.color_palettes import relative_luminance
from zapada.app.ui.gpu import (
    ImageSink,
    QuadBatch,
    TextAtlas,
    clip_rects,
    frame_rects,
    outline_rects,
    premultiplied,
    snap_rects,
)
from zapada.app.ui.live_text import translate
from zapada.app.ui.note_gaps import trim_repeated_notes
from zapada.app.viewers.glide_lines import add_glide_lines, glide_rects
from zapada.app.viewers.note_index import (
    BLACK_KEY_SHARE,
    HAND_LEFT,
    HAND_RIGHT,
    VisibleNotes,
    overlapping_positions,
    pitch_name,
    sounding_mask,
)
from zapada.app.viewers.time_window import count_marks, falling_lookahead, window_bounds
from zapada.instruments.keyboard_geometry import HIGHEST_PITCH, KEY_COUNT, LOWEST_PITCH, UNIT_LAYOUT, is_black_key
from zapada.transcription.glides import GlidePaths
from zapada.works.view_state import ROLL_MODES

SCROLL, FALLING = ROLL_MODES
KEYBOARD_GUTTER = 40.0
KEYBOARD_STRIP = 22.0
RANGE_MARGIN = 2
MIN_PITCH_ROWS = 25
ROW_PIXELS = 7.0
# A roll with a fingering on its notes asks for taller rows and its blocks are at least this tall, centered on their
# row, so the text inside can be read.
LABELED_ROW_PIXELS = 9.0
LABELED_BLOCK_HEIGHT = 14.0
BLOCK_TEXT_PIXEL_SIZE = 10
BLOCK_PADDING = 3.0
NAME_GAP = 3.0
EDGE_LABEL_HEIGHT = 10.0
NOW_PILL_HEIGHT = 14.0
LEGEND_SWATCH = 8.0
# Lines of the treble (E4 G4 B4 D5 F5) and bass (G2 B2 D3 F3 A3) staves drawn faint behind the notes.
STAFF_PITCHES = (43, 47, 50, 53, 57, 64, 67, 71, 74, 77)
# Text color on a block: dark ink on light tones and white on dark ones.
DARK_INK, LIGHT_INK = QColor("#1d1105"), QColor("#ffffff")
LIGHT_TONE_LUMINANCE = 0.3
MIN_SCROLL_HEIGHT = 96.0
MIN_FALLING_HEIGHT = 140.0
ALPHA_FUTURE, ALPHA_PAST = 0.8, 0.4
# The glow around what sounds and the thin frame of the next note of each line (gap from the block and width).
GLOW_SPREAD = 2.0
NEXT_FRAME_GAP, NEXT_FRAME_WIDTH = 1.5, 1.0
NOTE_RADIUS = 3.0
NOTE_GAP = 1.5
MIN_NOTE_LENGTH = 3.0
LABEL_PIXEL_SIZE = 9
MIN_LABEL_ROW = 6.0
UNKNOWN_VELOCITY_ALPHA = 215
MIN_ALPHA = 70
MAX_ALPHA = 255


def velocity_alpha(velocities: np.ndarray) -> np.ndarray:
    """The opacity (0 to 1) of each note from its MIDI velocity (1 to 127); an unknown one (0) gets a fixed opacity."""
    velocity = velocities.astype(np.float64)
    return np.where(velocity <= 0, UNKNOWN_VELOCITY_ALPHA,
                    (MIN_ALPHA + (MAX_ALPHA - MIN_ALPHA) * np.minimum(velocity, 127) / 127).astype(np.int64)) / 255.0


def build_roll_notes(visible: VisibleNotes, hands: np.ndarray | None, layer_color: QColor, plot: QRectF,
                     window_start: float, seconds_to_x: float, row_height: float,
                     transpose: int = 0, top_pitch: int = HIGHEST_PITCH,
                     pitch_count: int = KEY_COUNT) -> tuple[np.ndarray, np.ndarray]:
    """Rectangles and premultiplied colors of the visible notes of a layer (without Python loops).

    The color is that of the hand when known (right amber, left sky blue) and the layer's otherwise; the opacity comes
    from the MIDI velocity (1 to 127), and an unknown one (0, a video source) gets a fixed opacity. `transpose` raises
    the rows by that many semitones; the ones that leave the 88 keys fall outside the area and are clipped.
    `top_pitch` and `pitch_count` bound the pitch axis (the 88 keys by default): the roll of an instrument viewer
    shows only the range of the part. A note followed on its row by another of the same pitch stops 2 px before it
    (note_gaps.trim_repeated_notes)."""
    x0 = plot.left() + (visible.starts - window_start) * seconds_to_x
    width = np.maximum(2.0, (visible.ends - visible.starts) * seconds_to_x - 1.0)
    width = trim_repeated_notes(x0, x0 + width, visible.pitches, 2.0) - x0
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


@dataclass(frozen=True)
class RollNotes:
    """The notes of the roll, sorted by start: start and end in seconds, MIDI pitch (the one shown, already with the
    viewer transposition), velocity (0 if unknown) and line of each one (index into `tones`, one per line of the
    section).

    Optional, per note: `labels`, the fingering written inside the block ("1-3", "4", "-4'", a button or a fret);
    `details`, what the tooltip adds to it (the string of a fret); `harmonics`, the harmonic number of a brass note (0
    if unknown); `colors`, an RGBA that replaces the tone of the line (0 keeps it: the bellows direction of the
    bandoneon). Per line, `titles` names each one in the legend (Trumpet 2). `glides`, the glides of the notes
    (drawn over them as their real curve)."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    pitches: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    velocities: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    lines: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    tones: tuple[QColor, ...] = ()
    longest: float = 0.0
    labels: tuple[str, ...] = ()
    details: tuple[str, ...] = ()
    harmonics: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    colors: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.uint32))
    titles: tuple[str, ...] = ()
    glides: GlidePaths = field(default_factory=GlidePaths)

    def __len__(self) -> int:
        return len(self.starts)

    @property
    def has_labels(self) -> bool:
        return bool(self.labels)


def build_roll_lane_notes(starts, ends, pitches, lines, tones: tuple[QColor, ...], velocities=None,
                          labels=(), details=(), harmonics=None, colors=None, titles=(),
                          glides: GlidePaths | None = None) -> RollNotes:
    """`RollNotes` sorted by start from lists or arrays; the optional per note values follow the same order."""
    starts = np.asarray(starts, dtype=np.float64)
    order = np.argsort(starts, kind="stable")
    ends = np.asarray(ends, dtype=np.float64)
    velocities = np.zeros(len(starts), dtype=np.int16) if velocities is None else np.asarray(velocities)
    longest = float((ends - starts).max()) if len(starts) else 0.0
    harmonics = np.zeros(0, dtype=np.int16) if harmonics is None else np.asarray(harmonics, dtype=np.int16)[order]
    colors = np.zeros(0, dtype=np.uint32) if colors is None else np.asarray(colors, dtype=np.uint32)[order]
    return RollNotes(starts[order], ends[order], np.asarray(pitches, dtype=np.int16)[order],
                     velocities.astype(np.int16)[order], np.asarray(lines, dtype=np.int32)[order],
                     tuple(QColor(tone) for tone in tones), longest,
                     tuple(labels[index] for index in order) if labels else (),
                     tuple(details[index] for index in order) if details else (), harmonics, colors, tuple(titles),
                     GlidePaths() if glides is None else glides)


# Layout of Scroll, without drawing.

def pitch_top(pitches, high: int, plot_top: float, row_height: float) -> np.ndarray:
    """The top of the row of each pitch: `high` is the first row."""
    return plot_top + (high - np.asarray(pitches, dtype=np.float64)) * row_height


def time_x(times, window_start: float, plot_left: float, seconds_to_x: float) -> np.ndarray:
    """The x of each time in a window that starts at `window_start`."""
    return plot_left + (np.asarray(times, dtype=np.float64) - window_start) * seconds_to_x


def block_height(row_height: float, has_labels: bool) -> float:
    """How tall a note is: its row (minus a pixel), or `LABELED_BLOCK_HEIGHT` when it carries a fingering."""
    plain = max(1.0, row_height - 1.0)
    return max(plain, LABELED_BLOCK_HEIGHT) if has_labels else plain


def block_rects(starts, ends, pitches, plot: QRectF, window_start: float, seconds_to_x: float, high: int,
                row_height: float, height: float) -> np.ndarray:
    """(x, y, width, height) of each note: from its start to its end, `height` tall and centered on its row; 2 px short
    of the next note of the same pitch (note_gaps.trim_repeated_notes)."""
    x0 = time_x(starts, window_start, plot.left(), seconds_to_x)
    width = np.maximum(2.0, (np.asarray(ends, dtype=np.float64) - np.asarray(starts, dtype=np.float64))
                       * seconds_to_x - 1.0)
    width = trim_repeated_notes(x0, x0 + width, pitches, 2.0) - x0
    top = pitch_top(pitches, high, plot.top(), row_height) + (row_height - height) / 2.0
    return np.stack([x0, top, width, np.full(len(x0), height)], axis=1)


def label_x(block_left: float, block_width: float, text_width: float) -> float | None:
    """Where the fingering goes inside its block (after a padding), or None if it does not fit."""
    if text_width + 2.0 * BLOCK_PADDING > block_width:
        return None
    return block_left + BLOCK_PADDING


def name_x(block_right: float, next_left: float, text_width: float) -> float | None:
    """Where the note name goes beside its block: right after it, if it fits before the next block at its
    height."""
    left = block_right + NAME_GAP
    return left if left + text_width + NAME_GAP <= next_left else None


def next_block_left(rects: np.ndarray, index: int, limit: float) -> float:
    """The left of the first block after block `index` that shares part of its height (the next one of its row or of
    a neighbor row, since a block with a fingering is taller than a row); `limit` if none."""
    left, top, _width, height = rects[index]
    after = (rects[:, 0] > left) & (rects[:, 1] < top + height) & (rects[:, 1] + rects[:, 3] > top)
    return float(min(rects[after, 0].min(), limit)) if after.any() else limit


def time_alphas(starts: np.ndarray, ends: np.ndarray, now: float) -> np.ndarray:
    """How strong each note is drawn by its time: full while it sounds (`sounding_mask`), dimmed once played and a
    little less than full before it starts."""
    played = np.asarray(ends) <= now
    return np.where(sounding_mask(starts, ends, now), 1.0, np.where(played, ALPHA_PAST, ALPHA_FUTURE))


def next_positions(starts: np.ndarray, lines: np.ndarray, now: float) -> np.ndarray:
    """The position of the next note of each line (the first one that starts after `now`), sorted."""
    coming = np.flatnonzero(np.asarray(starts) > now)
    if not len(coming):
        return coming
    _lines, first = np.unique(np.asarray(lines)[coming], return_index=True)
    return np.sort(coming[first])


def edge_label_pitches(priority, low: int, high: int, row_height: float,
                       label_height: float = EDGE_LABEL_HEIGHT) -> list[int]:
    """The pitches named on the edge, in order of `priority` (the notes in sight first, then each C): each one inside
    the range and not closer to an already named one than the height of a label."""
    rows_apart = max(1, int(np.ceil(label_height / max(row_height, 0.1))))
    chosen: list[int] = []
    for pitch in priority:
        pitch = int(pitch)
        if low <= pitch <= high and pitch not in chosen and all(abs(pitch - other) >= rows_apart
                                                                for other in chosen):
            chosen.append(pitch)
    return chosen


def staff_line_pitches(low: int, high: int) -> np.ndarray:
    """The pitches of the treble and bass staff lines inside the range."""
    pitches = np.array(STAFF_PITCHES)
    return pitches[(pitches >= low) & (pitches <= high)]


def grid_times(measure_times: np.ndarray, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
    """(bars, beats) between `start` and `end`: the time of each bar line and of each beat inside the bars."""
    marks = count_marks(measure_times, start, end)
    bars = np.array([mark.time for mark in marks if mark.is_downbeat], dtype=np.float64)
    beats = np.array([mark.time for mark in marks if mark.beat and not mark.is_downbeat], dtype=np.float64)
    return bars, beats


def note_at(rects: np.ndarray, x: float, y: float) -> int:
    """The position of the block under (x, y), the last drawn (on top) when several overlap; -1 if none."""
    if not len(rects):
        return -1
    inside = np.flatnonzero((rects[:, 0] <= x) & (x <= rects[:, 0] + rects[:, 2])
                            & (rects[:, 1] <= y) & (y <= rects[:, 1] + rects[:, 3]))
    return int(inside[-1]) if len(inside) else -1


def ink_for(tone: QColor) -> QColor:
    """The color of a text on a block of `tone`."""
    return DARK_INK if relative_luminance(tone.name()) > LIGHT_TONE_LUMINANCE else LIGHT_INK


def block_text(label: str, harmonic: int, show_harmonics: bool) -> str:
    """What is written inside a block: the fingering and, if asked and known, the harmonic number."""
    if show_harmonics and harmonic > 0 and label:
        return translate("RollLane", "{fingering} h{harmonic}",
                         "fingering and harmonic number on a note block; h abbreviates harmonic").format(
            fingering=label, harmonic=harmonic)
    return label


def line_shades(color: QColor, count: int) -> tuple[QColor, ...]:
    """One tone of the part color per line of the section: line 1 (the highest) the lightest."""
    hue, saturation, value, alpha = color.getHsvF()
    if count < 2:
        return (QColor(color),) * count
    return tuple(QColor.fromHsvF(max(hue, 0.0), saturation * (0.55 + 0.45 * step / (count - 1)),
                                 max(0.45, value * (1.0 - 0.45 * step / (count - 1))), alpha)
                 for step in range(count))


def pitch_range(pitches: np.ndarray) -> tuple[int, int]:
    """From the lowest to the highest shown: the range of the part plus a margin, of at least `MIN_PITCH_ROWS` rows
    (about 2 octaves) and inside the 88 keys."""
    if not len(pitches):
        return 55, 79
    low, high = int(pitches.min()) - RANGE_MARGIN, int(pitches.max()) + RANGE_MARGIN
    missing = MIN_PITCH_ROWS - (high - low + 1)
    if missing > 0:
        low -= missing // 2
        high += missing - missing // 2
    low, high = max(LOWEST_PITCH, low), min(HIGHEST_PITCH, high)
    if high - low + 1 < MIN_PITCH_ROWS:
        low, high = (LOWEST_PITCH, LOWEST_PITCH + MIN_PITCH_ROWS - 1) if low == LOWEST_PITCH \
            else (HIGHEST_PITCH - MIN_PITCH_ROWS + 1, HIGHEST_PITCH)
    return low, high


def key_columns(low: int, high: int, width: float) -> tuple[np.ndarray, np.ndarray]:
    """(x, width) of the keys from `low` to `high` with the piano layout spread over `width` pixels."""
    layout = np.array(UNIT_LAYOUT[low - LOWEST_PITCH:high - LOWEST_PITCH + 1], dtype=np.float64)
    left = float(layout[:, 0].min())
    scale = width / float((layout[:, 0] + layout[:, 1]).max() - left)
    return (layout[:, 0] - left) * scale, layout[:, 1] * scale


class RollLane:
    """Roll lane, in Scroll or in Falling.

    The scene that owns it sets what it knows of its notes: `note_name` (how a pitch is written), `fingering_text`
    (the tooltip line of a fingering, from its label and detail), `measure_times` (the bar grid), `show_harmonics`
    and `show_help` (the first time hint, on screen only)."""

    def __init__(self, key: str) -> None:
        font = QFont()
        font.setPixelSize(LABEL_PIXEL_SIZE)
        self._labels = TextAtlas(font, f"{key}.roll-lane")
        block_font = QFont()
        block_font.setPixelSize(BLOCK_TEXT_PIXEL_SIZE)
        block_font.setBold(True)
        self._block_labels = TextAtlas(block_font, f"{key}.roll-lane.blocks")
        self.mode = SCROLL
        self.notes = RollNotes()
        self.transpose = 0
        self.measure_times = np.zeros(0)
        self.show_harmonics = False
        self.show_help = False
        self.note_name: Callable[[int], str] = pitch_name
        self.fingering_text: Callable[[str, str], str] | None = None
        self._low, self._high = pitch_range(self.notes.pitches)

    def set_mode(self, mode: str) -> None:
        self.mode = mode

    def set_notes(self, notes: RollNotes) -> None:
        self.notes = notes
        self._refresh_range()

    def set_transpose(self, semitones: int) -> None:
        self.transpose = semitones
        self._refresh_range()

    def set_measure_times(self, times) -> None:
        self.measure_times = np.asarray(times, dtype=np.float64)

    def _refresh_range(self) -> None:
        self._low, self._high = pitch_range(self.notes.pitches.astype(np.int64) + self.transpose)

    @property
    def row_count(self) -> int:
        return self._high - self._low + 1

    def preferred_height(self, available: float) -> float:
        if self.mode == FALLING:
            return max(MIN_FALLING_HEIGHT, available * 0.5)
        row_pixels = LABELED_ROW_PIXELS if self.notes.has_labels else ROW_PIXELS
        return min(max(MIN_SCROLL_HEIGHT, self.row_count * row_pixels), max(MIN_SCROLL_HEIGHT, available * 0.5))

    def plot_rect(self, rect: QRectF) -> QRectF:
        """Where the notes go: without the keyboard on the left (Scroll) or the strip of keys at the bottom
        (Falling)."""
        if self.mode == FALLING:
            return QRectF(rect.left(), rect.top(), rect.width(), max(1.0, rect.height() - KEYBOARD_STRIP))
        return QRectF(rect.left() + KEYBOARD_GUTTER, rect.top(), max(1.0, rect.width() - KEYBOARD_GUTTER),
                      rect.height())

    def lookahead(self, window_seconds: float) -> float:
        """Seconds that fall in Falling: what in Scroll lies right of the playhead."""
        return falling_lookahead(window_seconds)

    def time_at_x(self, x: float, rect: QRectF, now: float, window_seconds: float) -> float:
        plot = self.plot_rect(rect)
        start, end = window_bounds(now, window_seconds)
        return start + (x - plot.left()) / max(1.0, plot.width()) * (end - start)

    def time_at_point(self, x: float, y: float, rect: QRectF, now: float, window_seconds: float) -> float:
        """The time of a point of the roll: by x in Scroll, by y in Falling (higher is later)."""
        if self.mode == SCROLL:
            return self.time_at_x(x, rect, now, window_seconds)
        plot = self.plot_rect(rect)
        return now + (plot.bottom() - y) / plot.height() * self.lookahead(window_seconds)

    def paint(self, batch: QuadBatch, renderer: ImageSink, rect: QRectF, now: float, window_seconds: float,
              ratio: float) -> None:
        batch.add_rect(rect.left(), rect.top(), rect.width(), rect.height(), theme.SURFACE)
        if self.mode == FALLING:
            self._paint_falling(batch, rect, now, window_seconds, ratio)
        else:
            self._paint_scroll(batch, rect, now, window_seconds, ratio)
        self._labels.register(renderer)
        self._block_labels.register(renderer)

    # Notes.

    def _positions(self, start: float, end: float, now: float) -> np.ndarray:
        """The notes in the window; without the upcoming ones when they are hidden."""
        notes = self.notes
        positions = overlapping_positions(notes.starts, notes.ends, notes.longest, start, end, is_inclusive=True)
        return positions

    def _visible(self, start: float, end: float, now: float) -> tuple[VisibleNotes, np.ndarray]:
        notes = self.notes
        positions = self._positions(start, end, now)
        visible = VisibleNotes(notes.starts[positions], notes.ends[positions],
                               notes.pitches[positions].astype(np.int64) + self.transpose,
                               notes.velocities[positions])
        return visible, notes.lines[positions]

    def _tone(self, line: int) -> QColor:
        tones = self.notes.tones
        return tones[min(line, len(tones) - 1)] if tones else QColor(theme.RIGHT_HAND)

    def _note_tone(self, position: int) -> QColor:
        """The color of a note: its own (the bellows of the bandoneon) or the tone of its line."""
        colors = self.notes.colors
        if len(colors) and colors[position]:
            return QColor.fromRgba(int(colors[position]))
        return self._tone(int(self.notes.lines[position]))

    def _colors(self, visible: VisibleNotes, lines: np.ndarray, now: float,
                positions: np.ndarray | None = None) -> np.ndarray:
        """Premultiplied colors: the tone of the line (or the note's own color), with the strength of the note and
        dimmer for what was already played."""
        tones = self.notes.tones or (QColor(theme.RIGHT_HAND),)
        bases = np.array([[tone.redF(), tone.greenF(), tone.blueF()] for tone in tones])
        rgb = bases[np.minimum(lines, len(tones) - 1)]
        own = self.notes.colors
        if positions is not None and len(own):
            chosen = own[positions]
            has_own = chosen != 0
            if has_own.any():
                rgb = rgb.copy()
                rgb[has_own, 0] = ((chosen[has_own] >> 16) & 0xFF) / 255.0
                rgb[has_own, 1] = ((chosen[has_own] >> 8) & 0xFF) / 255.0
                rgb[has_own, 2] = (chosen[has_own] & 0xFF) / 255.0
        alpha = velocity_alpha(visible.velocities)
        alpha = alpha * time_alphas(visible.starts, visible.ends, now)
        colors = np.empty((len(alpha), 4), dtype=np.float32)
        colors[:, :3] = rgb * alpha[:, None]
        colors[:, 3] = alpha
        return colors

    def sounding_positions(self, now: float) -> np.ndarray:
        """The positions (in `notes`) of the notes sounding at `now` (`sounding_mask`)."""
        notes = self.notes
        positions = overlapping_positions(notes.starts, notes.ends, notes.longest, now, now)
        return positions[sounding_mask(notes.starts[positions], notes.ends[positions], now)]

    def _sounding(self, now: float) -> np.ndarray:
        """The notes sounding at `now`: (pitch, line) per row."""
        notes = self.notes
        playing = self.sounding_positions(now)
        return np.stack([notes.pitches[playing].astype(np.int64) + self.transpose,
                         notes.lines[playing].astype(np.int64)], axis=1)

    @staticmethod
    def _add_snapped(batch: QuadBatch, rects: np.ndarray, colors, clip: QRectF, ratio: float,
                     radius: float = 0.0) -> None:
        if not len(rects):
            return
        clipped, _uvs, keep = clip_rects(snap_rects(rects, ratio), None, clip)
        if len(clipped):
            colors = np.asarray(colors, dtype=np.float32)
            batch.add_shapes(clipped, colors if colors.ndim == 1 else colors[keep], radius=radius)

    @classmethod
    def _add_note_outlines(cls, batch: QuadBatch, rects: np.ndarray, clip: QRectF, ratio: float) -> None:
        """The outline of the notes of the high contrast variant, behind them."""
        grown = outline_rects(rects)
        if grown is not None:
            cls._add_snapped(batch, grown, premultiplied(theme.NOTE_OUTLINE), clip, ratio,
                             NOTE_RADIUS + theme.note_outline_width())

    # Scroll: geometry shared by the drawing and the tooltip.

    def _scroll_geometry(self, rect: QRectF, now: float, window_seconds: float):
        """(plot, row height, window start, seconds to x, visible positions, their block rects)."""
        plot = self.plot_rect(rect)
        row_height = plot.height() / self.row_count
        start, end = window_bounds(now, window_seconds)
        seconds_to_x = plot.width() / (end - start)
        positions = self._positions(start, end, now)
        notes = self.notes
        rects = block_rects(notes.starts[positions], notes.ends[positions],
                            notes.pitches[positions].astype(np.int64) + self.transpose, plot, start, seconds_to_x,
                            self._high, row_height, block_height(row_height, notes.has_labels))
        return plot, row_height, start, seconds_to_x, positions, rects

    def note_at_point(self, x: float, y: float, rect: QRectF, now: float, window_seconds: float) -> int:
        """The position (in `notes`) of the note under (x, y) in Scroll; -1 if none (or in Falling)."""
        if self.mode != SCROLL or not len(self.notes):
            return -1
        plot, _row, _start, _scale, positions, rects = self._scroll_geometry(rect, now, window_seconds)
        if not plot.contains(x, y):
            return -1
        found = note_at(rects, x, y)
        return int(positions[found]) if found >= 0 else -1

    def tooltip_text(self, position: int) -> str:
        """What the tooltip of a note says, one fact per line: its name, its line, its fingering, its harmonic and
        its length."""
        notes = self.notes
        texts = [self.note_name(int(notes.pitches[position]) + self.transpose)]
        line = int(notes.lines[position])
        if line < len(notes.titles) and notes.titles[line]:
            texts.append(notes.titles[line])
        label = notes.labels[position] if notes.labels else ""
        if label and self.fingering_text is not None:
            texts.append(self.fingering_text(label, notes.details[position] if notes.details else ""))
        harmonic = int(notes.harmonics[position]) if len(notes.harmonics) else 0
        if harmonic > 0:
            texts.append(translate("RollLane", "Harmonic {number}").format(number=harmonic))
        seconds = float(notes.ends[position] - notes.starts[position])
        texts.append(translate("RollLane", "Lasts {seconds} s").format(seconds=QLocale().toString(seconds, "f", 2)))
        return "\n".join(texts)

    # Scroll.

    def _paint_scroll(self, batch: QuadBatch, rect: QRectF, now: float, window_seconds: float, ratio: float) -> None:
        plot, row_height, start, seconds_to_x, positions, rects = self._scroll_geometry(rect, now, window_seconds)
        rows = self.row_count
        pitches = np.arange(self._high, self._low - 1, -1)
        tops = plot.top() + np.arange(rows) * row_height
        is_black = np.array([is_black_key(int(pitch)) for pitch in pitches])
        row_rects = np.stack([np.full(rows, plot.left()), tops, np.full(rows, plot.width()),
                              np.full(rows, row_height)], axis=1)
        row_colors = np.where(is_black[:, None], premultiplied(theme.ROLL_BLACK_ROW),
                              premultiplied(theme.ROLL_WHITE_ROW))
        self._add_snapped(batch, row_rects, row_colors, plot, ratio)
        is_c = pitches % 12 == 0
        count = int(is_c.sum())
        octave_lines = np.stack([np.full(count, plot.left()), tops[is_c] + row_height - 0.5,
                                 np.full(count, plot.width()), np.ones(count)], axis=1)
        self._add_snapped(batch, octave_lines, premultiplied(theme.ROLL_OCTAVE_LINE), plot, ratio)
        staff = staff_line_pitches(self._low, self._high)
        staff_lines = np.stack([np.full(len(staff), plot.left()),
                                pitch_top(staff, self._high, plot.top(), row_height) + row_height / 2.0 - 0.5,
                                np.full(len(staff), plot.width()), np.ones(len(staff))], axis=1)
        self._add_snapped(batch, staff_lines, premultiplied(theme.GRID_SOFT), plot, ratio)
        self._paint_grid(batch, plot, start, start + plot.width() / seconds_to_x, seconds_to_x, ratio)
        notes = self.notes
        if len(positions):
            visible = VisibleNotes(notes.starts[positions], notes.ends[positions],
                                   notes.pitches[positions].astype(np.int64) + self.transpose,
                                   notes.velocities[positions])
            is_sounding = sounding_mask(visible.starts, visible.ends, now)
            if is_sounding.any():
                glow = rects[is_sounding] + np.array([-GLOW_SPREAD, -GLOW_SPREAD, 2 * GLOW_SPREAD, 2 * GLOW_SPREAD])
                self._add_snapped(batch, glow, premultiplied(theme.NOTE_GLOW), plot, ratio, NOTE_RADIUS + GLOW_SPREAD)
            self._add_note_outlines(batch, rects, plot, ratio)
            self._add_snapped(batch, rects, self._colors(visible, notes.lines[positions], now, positions), plot,
                              ratio, NOTE_RADIUS)
            self._paint_scroll_glides(batch, plot, start, start + plot.width() / seconds_to_x, seconds_to_x,
                                      row_height)
            coming = next_positions(visible.starts, notes.lines[positions], now)
            if len(coming):
                frames = frame_rects(rects[coming], NEXT_FRAME_GAP, NEXT_FRAME_WIDTH)
                tones = [premultiplied(self._note_tone(int(position))) for position in positions[coming]]
                self._add_snapped(batch, frames, np.tile(np.array(tones, dtype=np.float32), (4, 1)), plot, ratio)
            self._paint_block_texts(batch, plot, positions, rects, now, ratio)
        playhead = plot.left() + (now - start) * seconds_to_x
        self._add_snapped(batch, np.array([[playhead - 1.0, plot.top(), 2.0, plot.height()]]),
                          premultiplied(theme.DANGER), plot, ratio)
        self._paint_now(batch, plot, playhead, ratio)
        self._paint_legend(batch, plot, ratio)
        if self.show_help:
            self._paint_help(batch, plot, ratio)
        self._paint_side_keys(batch, rect, plot, pitches, tops, row_height, now, positions, ratio)

    def _paint_scroll_glides(self, batch: QuadBatch, plot: QRectF, start: float, end: float, seconds_to_x: float,
                             row_height: float) -> None:
        """The glides over the notes: the real curve from the note they leave to the one they reach."""
        def to_point(times: np.ndarray, pitches: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            return (time_x(times, start, plot.left(), seconds_to_x),
                    pitch_top(pitches + self.transpose, self._high, plot.top(), row_height) + row_height / 2.0)

        add_glide_lines(batch, glide_rects(self.notes.glides, start, end, to_point), plot)

    def _paint_grid(self, batch: QuadBatch, plot: QRectF, start: float, end: float, seconds_to_x: float,
                    ratio: float) -> None:
        """The bar lines, and fainter the beats, of the work behind the notes."""
        bars, beats = grid_times(self.measure_times, start, end)
        for times, color in ((beats, theme.GRID_FAINT), (bars, theme.KEY_MEASURE_LINE)):
            xs = time_x(times, start, plot.left(), seconds_to_x)
            lines = np.stack([xs, np.full(len(xs), plot.top()), np.ones(len(xs)), np.full(len(xs), plot.height())],
                             axis=1)
            self._add_snapped(batch, lines, premultiplied(color), plot, ratio)

    def _paint_block_texts(self, batch: QuadBatch, plot: QRectF, positions: np.ndarray, rects: np.ndarray,
                           now: float, ratio: float) -> None:
        """The fingering inside each block, if it fits, and the note name beside it, if there is room before the
        next block at its height."""
        notes = self.notes
        if not notes.has_labels:
            return
        atlas = self._block_labels
        for index, position in enumerate(positions):
            left, top, width, height = rects[index]
            if left > plot.right() or left + width < plot.left():
                continue
            is_past = notes.ends[position] <= now
            harmonic = int(notes.harmonics[position]) if len(notes.harmonics) else 0
            text = block_text(notes.labels[position], harmonic, self.show_harmonics)
            baseline = top + height / 2.0 + BLOCK_TEXT_PIXEL_SIZE * 0.36
            if text:
                ink = QColor(ink_for(self._note_tone(int(position))))
                if is_past:
                    ink.setAlphaF(0.55)
                text_left = label_x(left, width, atlas.entry(text, ink, ratio).logical_width)
                if text_left is not None and text_left >= plot.left():
                    atlas.add_text(batch, text, text_left, baseline, ink, ratio)
            name = self.note_name(int(notes.pitches[position]) + self.transpose)
            if name == text:
                continue
            next_left = next_block_left(rects, index, plot.right())
            color = QColor(theme.TEXT_FAINT if is_past else theme.TEXT_MUTED)
            name_left = name_x(left + width, next_left, self._labels.entry(name, color, ratio).logical_width)
            if name_left is not None and name_left >= plot.left():
                self._labels.add_text(batch, name, name_left, top + height / 2.0 + LABEL_PIXEL_SIZE * 0.36, color,
                                      ratio)

    def _paint_now(self, batch: QuadBatch, plot: QRectF, playhead: float, ratio: float) -> None:
        """The "Now" mark on top of the playhead."""
        text = translate("RollLane", "Now")
        color = QColor(LIGHT_INK)
        width = self._labels.entry(text, color, ratio).logical_width + 8.0
        left = max(plot.left(), playhead - width / 2.0)
        batch.add_rect(left, plot.top() + 1.0, width, NOW_PILL_HEIGHT, theme.DANGER, NOW_PILL_HEIGHT / 2.0)
        self._labels.add_text(batch, text, left + 4.0, plot.top() + 1.0 + NOW_PILL_HEIGHT / 2.0 + 3.5, color, ratio)

    def _paint_legend(self, batch: QuadBatch, plot: QRectF, ratio: float) -> None:
        """The name of each line in its tone, at the top right, when the roll has more than one named line."""
        titles = self.notes.titles
        if len(titles) < 2:
            return
        color = QColor(theme.TEXT)
        widths = [self._labels.entry(title, color, ratio).logical_width for title in titles]
        item = [LEGEND_SWATCH + 4.0 + width + 10.0 for width in widths]
        total = sum(item) + 6.0
        if total > plot.width() * 0.6:
            return
        left = plot.right() - total - 4.0
        top = plot.top() + 2.0
        batch.add_rect(left, top, total, NOW_PILL_HEIGHT, theme.DRUM_LABEL_BACKGROUND, 3.0)
        x = left + 6.0
        for line, title in enumerate(titles):
            batch.add_rect(x, top + (NOW_PILL_HEIGHT - LEGEND_SWATCH) / 2.0, LEGEND_SWATCH, LEGEND_SWATCH,
                           self._tone(line), 2.0)
            self._labels.add_text(batch, title, x + LEGEND_SWATCH + 4.0, top + NOW_PILL_HEIGHT / 2.0 + 3.5, color,
                                  ratio)
            x += item[line]

    def _paint_help(self, batch: QuadBatch, plot: QRectF, ratio: float) -> None:
        """The first time hint, at the bottom: how to read the roll."""
        text = translate("RollLane", "Each block is a note: higher is higher pitch, longer lasts longer, the "
                                     "fingering is inside. Point at a note to see it in full.")
        color = QColor(theme.TEXT)
        width = self._labels.entry(text, color, ratio).logical_width + 12.0
        if width > plot.width() - 8.0:
            return
        left = plot.right() - width - 4.0
        top = plot.bottom() - NOW_PILL_HEIGHT - 3.0
        batch.add_rect(left, top, width, NOW_PILL_HEIGHT, theme.DRUM_LABEL_BACKGROUND, 3.0)
        self._labels.add_text(batch, text, left + 6.0, top + NOW_PILL_HEIGHT / 2.0 + 3.5, color, ratio)

    def _paint_side_keys(self, batch: QuadBatch, rect: QRectF, plot: QRectF, pitches: np.ndarray, tops: np.ndarray,
                         row_height: float, now: float, positions: np.ndarray, ratio: float) -> None:
        """The small keyboard on the left: white and black keys of the rows, the sounding ones in the tone of their
        line, and the names of the notes in sight and of each C."""
        rows = len(pitches)
        is_black = np.array([is_black_key(int(pitch)) for pitch in pitches])
        left, width = rect.left(), KEYBOARD_GUTTER
        keys = np.stack([np.full(rows, left), tops, np.where(is_black, width * BLACK_KEY_SHARE, width),
                         np.full(rows, row_height)], axis=1)
        base = np.stack([np.full(rows, left), tops, np.full(rows, width), np.full(rows, row_height)], axis=1)
        gutter = QRectF(left, plot.top(), width, plot.height())
        self._add_snapped(batch, base, premultiplied(theme.KEY_WHITE_SHADE), gutter, ratio)
        self._add_snapped(batch, keys, np.where(is_black[:, None], premultiplied(theme.KEY_BLACK),
                                                premultiplied(theme.KEY_WHITE)), gutter, ratio)
        for pitch, line in self._sounding(now):
            if self._low <= pitch <= self._high:
                top = plot.top() + (self._high - int(pitch)) * row_height
                self._add_snapped(batch, np.array([[left, top, width, row_height]]),
                                  premultiplied(self._tone(int(line))), gutter, ratio)
        in_sight = self.notes.pitches[positions].astype(np.int64) + self.transpose
        priority = [*dict.fromkeys(int(pitch) for pitch in in_sight),
                    *(int(pitch) for pitch in pitches if pitch % 12 == 0)]
        if row_height * 2.0 >= MIN_LABEL_ROW:
            for pitch in edge_label_pitches(priority, self._low, self._high, row_height):
                name = self.note_name(pitch)
                found = self._labels.entry(name, theme.KEY_LABEL, ratio)
                center = plot.top() + (self._high - pitch) * row_height + row_height / 2.0
                text_left = left + width - found.logical_width - 2.0
                # A white backing keeps the name legible over a black or a sounding key.
                batch.add_rect(text_left - 1.0, center - EDGE_LABEL_HEIGHT / 2.0, found.logical_width + 2.0,
                               EDGE_LABEL_HEIGHT, theme.KEY_WHITE)
                self._labels.add_text(batch, name, text_left, center + LABEL_PIXEL_SIZE * 0.36, theme.KEY_LABEL,
                                      ratio)
        batch.add_rect(left + width, plot.top(), 1.0, plot.height(), theme.BORDER)

    # Falling.

    def _paint_falling(self, batch: QuadBatch, rect: QRectF, now: float, window_seconds: float, ratio: float) -> None:
        plot = self.plot_rect(rect)
        pitches = np.arange(self._low, self._high + 1)
        xs, widths = key_columns(self._low, self._high, plot.width())
        xs = xs + plot.left()
        is_black = np.array([is_black_key(int(pitch)) for pitch in pitches])
        column_rects = np.stack([xs, np.full(len(xs), plot.top()), widths, np.full(len(xs), plot.height())], axis=1)
        self._add_snapped(batch, column_rects, np.where(is_black[:, None], premultiplied(theme.ROLL_BLACK_ROW),
                                                        premultiplied(theme.ROLL_WHITE_ROW)), plot, ratio)
        octave = pitches % 12 == 0
        count = int(octave.sum())
        divider = np.stack([xs[octave], np.full(count, plot.top()), np.ones(count), np.full(count, plot.height())],
                           axis=1)
        self._add_snapped(batch, divider, premultiplied(theme.ROLL_OCTAVE_LINE), plot, ratio)
        lookahead = self.lookahead(window_seconds)
        visible, lines_of = self._visible(now, now + lookahead, now)
        if len(visible):
            column = visible.pitches - self._low
            inside = (column >= 0) & (column < len(pitches))
            column = np.where(inside, column, 0)
            pixels_per_second = plot.height() / lookahead
            bottom = plot.bottom() - (visible.starts - now) * pixels_per_second - NOTE_GAP
            top = plot.bottom() - (visible.ends - now) * pixels_per_second
            top = np.where(bottom - top < MIN_NOTE_LENGTH, bottom - MIN_NOTE_LENGTH, top)
            top = -trim_repeated_notes(-bottom, -top, visible.pitches, MIN_NOTE_LENGTH)
            rects = np.stack([xs[column] + 1.0, top, np.maximum(1.0, widths[column] - 2.0), bottom - top], axis=1)
            colors = self._colors(visible, lines_of, now)
            self._add_note_outlines(batch, rects[inside], plot, ratio)
            self._add_snapped(batch, rects[inside], colors[inside], plot, ratio, NOTE_RADIUS)
            centers = xs + widths / 2.0

            def to_point(times: np.ndarray, pitches: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
                return (np.interp(pitches + self.transpose - self._low, np.arange(len(centers)), centers),
                        plot.bottom() - (times - now) * pixels_per_second)

            add_glide_lines(batch, glide_rects(self.notes.glides, now, now + lookahead, to_point, is_vertical=True),
                            plot)
        self._add_snapped(batch, np.array([[plot.left(), plot.bottom() - 1.0, plot.width(), 1.0]]),
                          premultiplied(theme.DANGER), plot, ratio)
        self._paint_bottom_keys(batch, rect, plot, pitches, xs, widths, is_black, now, ratio)

    def _paint_bottom_keys(self, batch: QuadBatch, rect: QRectF, plot: QRectF, pitches: np.ndarray, xs: np.ndarray,
                           widths: np.ndarray, is_black: np.ndarray, now: float, ratio: float) -> None:
        """The strip of keys at the bottom, where the notes land: the sounding ones in the tone of their line."""
        strip = QRectF(rect.left(), plot.bottom(), rect.width(), KEYBOARD_STRIP)
        top, height = strip.top(), strip.height()
        white = ~is_black
        count = int(white.sum())
        white_rects = np.stack([xs[white], np.full(count, top), widths[white], np.full(count, height)], axis=1)
        self._add_snapped(batch, white_rects, premultiplied(theme.KEY_WHITE), strip, ratio)
        gaps = np.stack([xs[white], np.full(count, top), np.ones(count), np.full(count, height)], axis=1)
        self._add_snapped(batch, gaps, premultiplied(theme.KEY_WHITE_SHADE), strip, ratio)
        count = int(is_black.sum())
        black_rects = np.stack([xs[is_black], np.full(count, top), widths[is_black],
                                np.full(count, height * BLACK_KEY_SHARE)], axis=1)
        self._add_snapped(batch, black_rects, premultiplied(theme.KEY_BLACK), strip, ratio)
        for pitch, line in self._sounding(now):
            if self._low <= pitch <= self._high:
                column = int(pitch) - self._low
                key_height = height * BLACK_KEY_SHARE if is_black[column] else height
                self._add_snapped(batch, np.array([[xs[column], top, widths[column], key_height]]),
                                  premultiplied(self._tone(int(line))), strip, ratio)
        for column in np.flatnonzero(pitches % 12 == 0):
            if widths[column] >= 8.0:
                self._labels.add_text(batch, pitch_name(int(pitches[column])), xs[column] + 1.0, top + height - 2.0,
                                      theme.KEY_LABEL, ratio)
