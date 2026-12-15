"""Karaoke viewer: the lyrics of the work in several lines, with the current one in the center.

- The current line is the last one already started (`lyrics.timeline.current_line_index`); before it go `lines_before`
  lines already sung, fainter, and after it `lines_after` coming ones.
- The syllable is painted from left to right while it is sung, up to its end in `lyrics.json` (the next syllable, at
  most 1.5 s).
- The scroll is smooth and comes only from time: when a line starts, the text rises one line in `SCROLL_SECONDS` with a
  curve that slows down at the end, and the size goes from that of the others to that of the current one in the same
  span. Two frames at the same time are equal (the viewer engine exports it as it is seen).
- A line that does not fit in width shrinks until it fits.

The text is rasterized once per syllable and color in an atlas at the largest size (`TextAtlas`) and drawn scaled;
the fill of the syllable being sung is the same image in the fill color, clipped. It is a GPU scene.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFont, QFontMetricsF
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.ui.gpu import ATLAS_PADDING, ImageSink, QuadBatch, RhiCanvas, TextAtlas
from zapada.app.viewers.viewer_engine import OffscreenSurface
from zapada.app.viewers.voice.karaoke_style import KaraokeStyle
from zapada.app.viewers.voice.line_editor import LineEditOverlay
from zapada.audio.playback_clock import PlaybackClock
from zapada.lyrics.timeline import LyricLine, current_line_index, syllable_fill

SCROLL_SECONDS = 0.5
LINE_SPACING = 1.7
SIDE_MARGIN = 32


@dataclass(frozen=True)
class TextPiece:
    """A syllable to draw: text, color, x and baseline of the unscaled text, scale, opacity and the share that is
    painted (`share`, 1 is whole)."""

    text: str
    color: QColor
    x: float
    baseline: float
    scale: float
    opacity: float
    share: float


def ease_out(progress: float) -> float:
    """Curve that starts fast and slows down at the end (cubic)."""
    progress = min(max(progress, 0.0), 1.0)
    return 1.0 - (1.0 - progress) ** 3


def scroll_position(lines: list[LyricLine], seconds: float) -> tuple[int, float]:
    """The current line and the scroll position in lines: line `position` sits in the center. When a line starts, the
    position goes from the previous one to the new one in SCROLL_SECONDS."""
    current = current_line_index(lines, seconds)
    if current < 0:
        return current, -1.0
    progress = ease_out((seconds - lines[current].start) / SCROLL_SECONDS)
    return current, current - 1 + progress


def line_opacity(offset: float, lines_before: int, lines_after: int) -> float:
    """Opacity of a line `offset` lines from the center: full inside what is shown and fading in the line entering or
    leaving."""
    if offset < 0:
        return min(max(lines_before + 1 + offset, 0.0), 1.0)
    return min(max(lines_after + 1 - offset, 0.0), 1.0)


class KaraokeScene:
    """The lyrics passing through the center. Not a widget: it uses width(), height(), devicePixelRatioF() and
    update()."""

    def _init_karaoke(self, clock: PlaybackClock) -> None:
        self.clock = clock
        self.lines: list[LyricLine] = []
        self.style = KaraokeStyle()
        self._atlas: TextAtlas | None = None
        self._metrics: QFontMetricsF | None = None
        self._build_atlas()

    def _build_atlas(self) -> None:
        font = QFont()
        font.setPixelSize(max(self.style.current_size, self.style.other_size))
        font.setBold(True)
        self._atlas = TextAtlas(font, f"karaoke.text.{font.pixelSize()}")
        self._metrics = QFontMetricsF(font)

    @property
    def atlas_size(self) -> int:
        return self._atlas.font.pixelSize()

    def set_lines(self, lines: list[LyricLine]) -> None:
        self.lines = list(lines)
        self.data_changed()

    def set_style(self, style: KaraokeStyle) -> None:
        is_new_size = max(style.current_size, style.other_size) != self.atlas_size
        self.style = style
        if is_new_size:
            self._build_atlas()
        self.update()

    def clear_color(self) -> QColor:
        return QColor(self.style.background_color)

    def line_pitch(self) -> float:
        return (self.style.current_size + self.style.other_size) / 2 * LINE_SPACING

    def layout_line(self, line: LyricLine, ratio: float) -> tuple[list[float], float]:
        """Where each syllable starts (at the atlas size) and the width of the line."""
        space = self._metrics.horizontalAdvance(" ")
        lefts = []
        cursor = 0.0
        for index, syllable in enumerate(line.syllables):
            if syllable.is_word_start and index:
                cursor += space
            lefts.append(cursor)
            cursor += self._atlas.entry(syllable.text, QColor(self.style.unsung_color), ratio).logical_width
        return lefts, cursor

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
        ratio = self.devicePixelRatioF()
        for piece in self.visible_pieces(ratio):
            self._add_piece(batch, piece, ratio)
        self._atlas.register(renderer)

    def visible_pieces(self, ratio: float) -> list[TextPiece]:
        """The syllables visible at this instant, with their place, size, opacity and how much of each one is
        painted."""
        if not self.lines:
            return []
        width, height = float(self.width()), float(self.height())
        now = self.clock.now()
        current, position = scroll_position(self.lines, now)
        style = self.style
        first = max(0, int(np.floor(position)) - style.lines_before - 1)
        last = min(len(self.lines) - 1, int(np.ceil(position)) + style.lines_after + 1)
        pitch = self.line_pitch()
        pieces: list[TextPiece] = []
        for index in range(first, last + 1):
            offset = index - position
            opacity = line_opacity(offset, style.lines_before, style.lines_after)
            if opacity <= 0.0:
                continue
            emphasis = max(0.0, 1.0 - abs(offset))
            size = style.other_size + (style.current_size - style.other_size) * emphasis
            center_y = height / 2 + offset * pitch
            pieces += self._line_pieces(self.lines[index], index, current, now, size, center_y, width, opacity, ratio)
        return pieces

    def _fit_scale(self, line_width: float, size: float, width: float) -> float:
        """The scale of a line of `line_width` (at the atlas size) shown at `size`: it shrinks until it fits."""
        scale = size / self.atlas_size
        available = max(1.0, width - 2 * SIDE_MARGIN)
        return available / line_width if line_width * scale > available else scale

    def visible_line_rects(self, ratio: float = 1.0) -> list[tuple[LyricLine, QRectF, float]]:
        """The lines on screen now with the rectangle their text takes and their opacity, for pointing at them
        (editing a line where it is drawn)."""
        if not self.lines:
            return []
        width, height = float(self.width()), float(self.height())
        _current, position = scroll_position(self.lines, self.clock.now())
        style = self.style
        first = max(0, int(np.floor(position)) - style.lines_before - 1)
        last = min(len(self.lines) - 1, int(np.ceil(position)) + style.lines_after + 1)
        rects = []
        for index in range(first, last + 1):
            offset = index - position
            opacity = line_opacity(offset, style.lines_before, style.lines_after)
            if opacity <= 0.0:
                continue
            size = style.other_size + (style.current_size - style.other_size) * max(0.0, 1.0 - abs(offset))
            _lefts, line_width = self.layout_line(self.lines[index], ratio)
            scale = self._fit_scale(line_width, size, width)
            center_y = height / 2 + offset * self.line_pitch()
            rects.append((self.lines[index], QRectF((width - line_width * scale) / 2, center_y - size * 0.7,
                                                     line_width * scale, size * 1.4), opacity))
        return rects

    def _line_colors(self, index: int, current: int) -> tuple[QColor, QColor | None]:
        """Base color of the line and, if it is the current one, the fill color."""
        style = self.style
        if index < current:
            return QColor(style.past_color), None
        if index == current:
            return QColor(style.unsung_color), QColor(style.fill_color)
        return QColor(style.upcoming_color), None

    def _line_pieces(self, line: LyricLine, index: int, current: int, now: float, size: float, center_y: float,
                     width: float, opacity: float, ratio: float) -> list[TextPiece]:
        lefts, line_width = self.layout_line(line, ratio)
        scale = self._fit_scale(line_width, size, width)
        left = (width - line_width * scale) / 2
        base, fill = self._line_colors(index, current)
        baseline = center_y + (self._metrics.ascent() - self._metrics.descent()) * scale / 2
        pieces = []
        for syllable, syllable_left in zip(line.syllables, lefts, strict=False):
            x = left + syllable_left * scale
            progress = syllable_fill(syllable, now) if fill is not None else 0.0
            if progress < 1.0:
                pieces.append(TextPiece(syllable.text, base, x, baseline, scale, opacity, 1.0))
            if progress > 0.0:
                pieces.append(TextPiece(syllable.text, fill, x, baseline, scale, opacity, progress))
        return pieces

    def _add_piece(self, batch: QuadBatch, piece: TextPiece, ratio: float) -> None:
        """A scaled syllable of the atlas; `share` clips its left part (the fill of what was already sung)."""
        entry = self._atlas.entry(piece.text, piece.color, ratio)
        padding = ATLAS_PADDING / ratio
        full_width = entry.width / ratio
        shown_width = full_width if piece.share >= 1.0 else padding + entry.logical_width * piece.share
        scale = piece.scale
        top = piece.baseline - (entry.ascent + padding) * scale
        rect = np.array([[piece.x - padding * scale, top, shown_width * scale, entry.height / ratio * scale]])
        self._atlas.add_entry(batch, piece.text, piece.color, rect, piece.opacity, shown_width * ratio)


class KaraokeWidget(KaraokeScene, RhiCanvas):
    """The karaoke in its QRhi widget."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self._init_karaoke(clock)
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.line_editor = LineEditOverlay(self)


class OffscreenKaraoke(KaraokeScene, OffscreenSurface):
    """The karaoke offscreen (viewer engine)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_karaoke(self.offscreen_clock)
