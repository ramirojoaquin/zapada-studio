"""Voice viewer: the notes of the voice as target bars over a pitch grid (one row per semitone), the original
voice curve (`pitch_curve` of `track-<track>.notes.json`), the lyrics of the work with the current syllable marked over
its bar, and the range of the instrument.

- **Range and octave**: the instrument of the part gives the range (the outer rows are darker). If the part
  does not fit, the whole part is shifted by the octaves that leave the most notes inside (`fit_voice_octave`; a melody
  is not cut note by note) and the bar says so. The curve shifts the same.
- **Transposition**: notes and curve shift like the audio.
- **Lyrics**: each syllable goes at its time, over the bar sounding when it starts or, if it falls on none, in the band
  at the bottom. The one sung now goes in the accent color and its bar lights.
- **Keyboard** (instrument viewer philosophy): on the left, a vertical keyboard aligned with the grid rows; the keys of
  the notes sounding now light in the part color. C is labeled on its key (and all the naturals if the row is tall) and
  the light blue range band sits on its right.
- **Mode** (Roll, Karaoke or Both): chosen and saved by `song_viewers`; the scene only draws the roll. The karaoke is
  that of `karaoke.py`, beside it (`voice_panel.py` on screen and `viewer_engine.SplitFrame` in the video).
- **My voice**: the live microphone pitch, as a thick line over the bars in the grid. It is placed at the time
  it was sung (calibrated latency already removed by `MicrophoneService`) and in the octave of the sounding bar (the
  melody counts the same an octave up or down); green within 50 cents of the note, red otherwise, white where there is
  no bar. It is not drawn in the piano roll (Scroll and Falling).
- **Options**: Lyrics, Original curve and My voice turn on and off.

It is a GPU scene like the tablature, in its QRhi widget and offscreen (video export).
"""
from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.gpu import ImageSink, QuadBatch, TextAtlas, premultiplied
from zapada.app.ui.note_gaps import trim_repeated_notes
from zapada.app.viewers.approach_cues import RingTargets, paint_cues
from zapada.app.viewers.note_index import BLACK_KEY_SHARE, pitch_name
from zapada.app.viewers.roll_lane import FALLING, RollLane, build_roll_lane_notes, line_shades
from zapada.app.viewers.scrolling_scene import ScrollingCanvas, ScrollingScene
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.voice_pitch import TOLERANCE_CENTS
from zapada.errors import CodedError
from zapada.instruments.keyboard_geometry import is_black_key
from zapada.instruments.model import Instrument
from zapada.lyrics.timeline import LyricLine, TimedSyllable

OCTAVE = 12
MAX_OCTAVE_SHIFT = 3
GRID_MARGIN_SEMITONES = 2
EMPTY_GRID = (48, 72)  # without notes or range, from C3 to C5
DEFAULT_VOICE_WINDOW_SECONDS = 8.0
LABEL_COLUMN_WIDTH = 52
RANGE_STRIP_WIDTH = 3.0
LYRICS_STRIP_HEIGHT = 24
BAR_FILL = 0.7
MIN_BAR_HEIGHT = 4.0
CURVE_THICKNESS = 2.0
# A syllable goes over the bar sounding when it starts (with this margin before the start of the note).
SYLLABLE_ONSET_TOLERANCE = 0.15
SYLLABLE_GAP = 3.0
OUT_OF_RANGE_SHADE = theme.OUT_OF_RANGE_SHADE
KEY_SEPARATOR = theme.KEY_SEPARATOR
# Widths of the roll and the karaoke when shown together (the karaoke beside it, on the right).
VOICE_BOTH_WEIGHTS = (62, 38)
CURVE_COLOR = theme.PITCH_CURVE
MY_VOICE_THICKNESS = 3.5
# How many readings are kept (60 s at 20 per second), how far apart 2 can be to join them with a line and how far back
# time can jump (a loop, a click on the timeline) without counting as a new attempt.
MY_VOICE_MAX_READINGS = 1200
MY_VOICE_GAP_SECONDS = 0.15
MY_VOICE_JUMP_BACK_SECONDS = 0.5


@dataclass(frozen=True, eq=False)
class PitchCurve:
    """The continuous pitch of the voice: a MIDI value with decimals every `step` seconds from `start` (NaN without
    voice). Compared by identity, like the note indexes: caches keep the curve they were built from."""

    start: float
    step: float
    midi: np.ndarray

    def __len__(self) -> int:
        return len(self.midi)

    def window(self, begin: float, end: float) -> tuple[np.ndarray, np.ndarray]:
        """The points between `begin` and `end` (one more on each side so the line reaches the edge)."""
        if not len(self.midi) or self.step <= 0:
            return np.zeros(0), np.zeros(0)
        first = max(0, int(np.floor((begin - self.start) / self.step)) - 1)
        last = min(len(self.midi), int(np.ceil((end - self.start) / self.step)) + 2)
        if first >= last:
            return np.zeros(0), np.zeros(0)
        indexes = np.arange(first, last)
        return self.start + indexes * self.step, self.midi[first:last]


def parse_pitch_curve(raw) -> PitchCurve | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("midi"), list):
        raise ValueError("pitch_curve has no midi list")
    values = np.array([np.nan if value is None else float(value) for value in raw["midi"]], dtype=np.float64)
    return PitchCurve(float(raw.get("start", 0.0)), float(raw["step"]), values)


def read_pitch_curve(path: Path) -> PitchCurve | None:
    """The curve of a track notes file (None if it has none, as in the tracks that are not voices)."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        return parse_pitch_curve(document.get("pitch_curve") if isinstance(document, dict) else None)
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise CodedError("notes-curve-unreadable", str(error), path=str(path)) from error


def fit_voice_octave(pitches: np.ndarray, low: int | None, high: int | None) -> int:
    """The octaves the whole part shifts to fit in the range: the one leaving the most notes inside and, on a tie,
    the closest to 0."""
    if low is None or high is None or not len(pitches):
        return 0
    values = np.asarray(pitches, dtype=np.int32)
    best, best_count = 0, int(np.count_nonzero((values >= low) & (values <= high)))
    for shift in sorted(range(-MAX_OCTAVE_SHIFT, MAX_OCTAVE_SHIFT + 1), key=abs):
        shifted = values + shift * OCTAVE
        count = int(np.count_nonzero((shifted >= low) & (shifted <= high)))
        if count > best_count:
            best, best_count = shift, count
    return best


@dataclass(frozen=True)
class VoiceNotes:
    """The notes as shown (transposed and shifted by octaves), the total shift of the curve in semitones and the grid
    rows (from `grid_low` to `grid_high`)."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    pitches: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    octave_shift: int = 0
    curve_shift: int = 0
    range_low: int | None = None
    range_high: int | None = None
    grid_low: int = EMPTY_GRID[0]
    grid_high: int = EMPTY_GRID[1]
    # The line of each note if the part is a split section (1 the highest; 0 without lines).
    lines: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))

    def __len__(self) -> int:
        return len(self.starts)


def build_voice_notes(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, instrument: Instrument | None,
                      transpose: int = 0, lines: np.ndarray | None = None) -> VoiceNotes:
    low = instrument.range_low if instrument is not None else None
    high = instrument.range_high if instrument is not None else None
    shown = np.asarray(pitches, dtype=np.int32) + transpose
    octave = fit_voice_octave(shown, low, high)
    shown = shown + octave * OCTAVE
    order = np.argsort(np.asarray(starts, dtype=np.float64), kind="stable")
    bounds = [value for value in (low, high) if value is not None]
    if len(shown):
        bounds += [int(shown.min()), int(shown.max())]
    grid_low, grid_high = (min(bounds) - GRID_MARGIN_SEMITONES, max(bounds) + GRID_MARGIN_SEMITONES) if bounds \
        else EMPTY_GRID
    line_numbers = np.zeros(len(shown), dtype=np.int32) if lines is None else np.asarray(lines, dtype=np.int32)
    return VoiceNotes(np.asarray(starts, dtype=np.float64)[order], np.asarray(ends, dtype=np.float64)[order],
                      shown[order], octave, transpose + octave * OCTAVE, low, high, grid_low, grid_high,
                      line_numbers[order])


def flatten_syllables(lines: list[LyricLine]) -> list[TimedSyllable]:
    return sorted((syllable for line in lines for syllable in line.syllables), key=lambda syllable: syllable.start)


class VoiceScene(ScrollingScene, RollLaneScene):
    """Pitch grid with the bars, the curve and the lyrics passing the playhead. Not a widget."""

    label_column_width = LABEL_COLUMN_WIDTH
    min_window_seconds = 2.0
    max_window_seconds = 30.0

    def _init_voice(self, clock: PlaybackClock) -> None:
        self._init_scrolling(clock, DEFAULT_VOICE_WINDOW_SECONDS)
        self.voice_notes = VoiceNotes()
        self.curve: PitchCurve | None = None
        self.syllables: list[TimedSyllable] = []
        self._syllable_starts = np.zeros(0)
        self.is_lyrics_visible = True
        self.is_curve_visible = True
        self.is_my_voice_visible = False
        self._my_voice_times: list[float] = []
        self._my_voice_midis: list[float] = []
        self.note_color = QColor(theme.ACCENT)
        self.roll_lane = RollLane("voice")
        self.notes_mode = ""
        # The approach cue of each coming note: at the playhead, on the pitch to sing.
        self._cue_targets = RingTargets()
        label_font = QFont()
        label_font.setPixelSize(11)
        self._labels = TextAtlas(label_font, "voice.labels")
        lyric_font = QFont()
        lyric_font.setPixelSize(14)
        lyric_font.setBold(True)
        self._lyrics = TextAtlas(lyric_font, "voice.lyrics")

    def set_voice(self, voice_notes: VoiceNotes, curve: PitchCurve | None) -> None:
        self.voice_notes = voice_notes
        self.curve = curve
        self.clear_my_voice()
        self._refresh_roll()
        self.data_changed()

    def _refresh_cue_targets(self) -> None:
        notes = self.voice_notes
        self._cue_targets = RingTargets(notes.starts, tuple((int(pitch),) for pitch in notes.pitches.tolist()))

    def _refresh_roll(self) -> None:
        self._refresh_cue_targets()
        notes = self.voice_notes
        has_lines = len(notes.lines) == len(notes) and len(notes) and int(notes.lines.max()) > 0
        lines = np.maximum(notes.lines - 1, 0) if has_lines else np.zeros(len(notes), dtype=np.int32)
        tones = line_shades(self.note_color, int(notes.lines.max())) if has_lines else (self.note_color,)
        self.roll_lane.set_notes(build_roll_lane_notes(notes.starts, notes.ends, notes.pitches, lines, tones))

    def roll_rect(self) -> QRectF:
        """Where the piano roll is: the whole viewer, minus the lyrics band at the bottom in Scroll."""
        strip = 0.0 if self.notes_mode == FALLING or not self.is_lyrics_visible or not self.syllables \
            else LYRICS_STRIP_HEIGHT
        return QRectF(0.0, 0.0, float(self.width()), max(1.0, self.height() - strip))

    def seek_time_at(self, x: float, y: float) -> float | None:
        """The time a click seeks to: that of the piano roll in Scroll or Falling; on the grid, by x."""
        if not self.notes_mode:
            return super().seek_time_at(x, y)
        rect = self.roll_rect()
        if not rect.contains(x, y):
            return None
        return self.roll_lane.time_at_point(x, y, rect, self.clock.now(), self.window_seconds)

    def set_lyrics(self, lines: list[LyricLine]) -> None:
        self.syllables = flatten_syllables(lines)
        self._syllable_starts = np.array([syllable.start for syllable in self.syllables], dtype=np.float64)
        self.data_changed()

    def set_lyrics_visible(self, is_visible: bool) -> None:
        self.is_lyrics_visible = is_visible
        self.update()

    def set_curve_visible(self, is_visible: bool) -> None:
        self.is_curve_visible = is_visible
        self.update()

    def set_my_voice_visible(self, is_visible: bool) -> None:
        self.is_my_voice_visible = is_visible
        if not is_visible:
            self.clear_my_voice()
        self.update()

    def clear_my_voice(self) -> None:
        self._my_voice_times.clear()
        self._my_voice_midis.clear()

    def add_my_voice_point(self, time: float, midi: float) -> None:
        """A microphone reading at the position of the work (`midi` NaN: silence). A large jump back starts a new
        attempt."""
        if self._my_voice_times and time < self._my_voice_times[-1] - MY_VOICE_JUMP_BACK_SECONDS:
            self.clear_my_voice()
        self._my_voice_times.append(time)
        self._my_voice_midis.append(midi)
        excess = len(self._my_voice_times) - MY_VOICE_MAX_READINGS
        if excess > 0:
            del self._my_voice_times[:excess]
            del self._my_voice_midis[:excess]
        self.update()

    def set_note_color(self, color: QColor) -> None:
        self.note_color = QColor(color)
        self._refresh_roll()
        self.update()

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def grid_rect(self) -> QRectF:
        """What the grid takes: the plane without the lyrics band at the bottom (if shown)."""
        plot = self.plot_rect()
        strip = LYRICS_STRIP_HEIGHT if self.is_lyrics_visible and self.syllables else 0.0
        return QRectF(plot.left(), plot.top() + 4.0, plot.width(), max(1.0, plot.height() - strip - 4.0))

    def row_height(self) -> float:
        notes = self.voice_notes
        return self.grid_rect().height() / (notes.grid_high - notes.grid_low + 1)

    def pitch_y(self, pitch: float) -> float:
        """The center of the row of a pitch (with decimals for the curve)."""
        grid = self.grid_rect()
        return grid.bottom() - (pitch - self.voice_notes.grid_low + 0.5) * self.row_height()

    def _paint_roll(self, batch: QuadBatch, renderer: ImageSink, ratio: float) -> None:
        """The piano roll instead of the grid; in Scroll the lyrics stay at the bottom, at the time of each syllable."""
        now = self.clock.now()
        rect = self.roll_rect()
        self.roll_lane.paint(batch, renderer, rect, now, self.window_seconds, ratio)
        if self.notes_mode != FALLING and self.is_lyrics_visible and self.syllables:
            plot = self.roll_lane.plot_rect(rect)
            strip = QRectF(plot.left(), 0.0, plot.width(), float(self.height()))
            start, end = self.visible_window()
            self._add_lyrics(batch, strip, now, start, end, plot.width() / (end - start), ratio, is_on_bars=False)
        self._lyrics.register(renderer)

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
        ratio = self.devicePixelRatioF()
        if self.notes_mode:
            self._paint_roll(batch, renderer, ratio)
            return
        width, height = float(self.width()), float(self.height())
        plot = self.plot_rect()
        now = self.clock.now()
        start, end = self.visible_window()
        seconds_to_x = plot.width() / (end - start)
        self._add_grid(batch, plot)
        current_bar = self._current_bar(now)
        self._add_bars(batch, plot, now, start, end, seconds_to_x, current_bar)
        if self.is_curve_visible and self.curve is not None:
            self._add_curve(batch, plot, start, end, seconds_to_x)
        if self.is_my_voice_visible:
            self._add_my_voice(batch, plot, start, end, seconds_to_x)
        if self.is_lyrics_visible and self.syllables:
            self._add_lyrics(batch, plot, now, start, end, seconds_to_x, ratio)
        playhead_x = plot.left() + (now - start) * seconds_to_x
        batch.add_rect(playhead_x - 1.0, 0.0, 2.0, height, theme.DANGER)
        # The ring closes onto the head of the note's bar (one row tall) and is born at most one row wide, so it
        # reaches no further than the centers of the neighboring semitones.
        radius = max(3.0, self.row_height() / 2)
        room = max(radius, self.row_height())
        paint_cues(batch, self._cue_targets,
                   lambda place: (QPointF(playhead_x, self.pitch_y(place[0])), radius, room), now)
        # The keyboard goes on top: what already passed hides under it.
        batch.add_rect(0.0, 0.0, LABEL_COLUMN_WIDTH, height, theme.SURFACE)
        self._add_keyboard(batch, ratio, self._sounding_pitches(now))
        batch.add_rect(0.0, height - 1.0, width, 1.0, theme.GRID_LINE)
        self._labels.register(renderer)
        self._lyrics.register(renderer)

    def _add_grid(self, batch: QuadBatch, plot: QRectF) -> None:
        notes = self.voice_notes
        row = self.row_height()
        for pitch in range(notes.grid_low, notes.grid_high + 1):
            y = self.pitch_y(pitch) - row / 2
            is_black = is_black_key(pitch)
            batch.add_rect(plot.left(), y, plot.width(), row,
                           theme.ROLL_BLACK_ROW if is_black else theme.ROLL_WHITE_ROW)
            if pitch % OCTAVE == 0:
                batch.add_rect(plot.left(), y + row - 0.5, plot.width(), 1.0, theme.ROLL_OCTAVE_LINE)
            is_in_range = notes.range_low is None or notes.range_low <= pitch <= notes.range_high
            if not is_in_range:
                batch.add_rect(plot.left(), y, plot.width(), row, OUT_OF_RANGE_SHADE)

    def _sounding_pitches(self, now: float) -> frozenset[int]:
        """The pitches of the notes sounding now (a choir can have several at once)."""
        notes = self.voice_notes
        is_sounding = (notes.starts <= now) & (now < notes.ends)
        return frozenset(int(pitch) for pitch in notes.pitches[is_sounding])

    def _add_keyboard(self, batch: QuadBatch, ratio: float, sounding: frozenset[int]) -> None:
        """The vertical keyboard of the grid: one row per semitone, the whites full width and the blacks shorter; the
        sounding ones go in the part color. C carries its name (all the naturals if the row is tall) and the range
        band sits on the right."""
        notes = self.voice_notes
        row = self.row_height()
        is_every_natural = row >= 13.0
        key_width = LABEL_COLUMN_WIDTH - RANGE_STRIP_WIDTH - 1.0
        pitches = range(notes.grid_low, notes.grid_high + 1)
        for pitch in pitches:
            for color in (theme.BACKGROUND, theme.KEY_LABEL, theme.ON_ACCENT):
                self._labels.entry(pitch_name(pitch), color, ratio)
        for pitch in pitches:
            top = self.pitch_y(pitch) - row / 2
            is_black = is_black_key(pitch)
            is_lit = pitch in sounding
            batch.add_rect(0.0, top, key_width, row, self.note_color if is_lit and not is_black else theme.KEY_WHITE)
            if is_black:
                batch.add_rect(0.0, top, key_width * BLACK_KEY_SHARE, row,
                               self.note_color if is_lit else theme.KEY_BLACK)
            batch.add_rect(0.0, top + row - 0.5, key_width, 1.0, KEY_SEPARATOR)
            is_in_range = notes.range_low is None or notes.range_low <= pitch <= notes.range_high
            if not is_in_range:
                batch.add_rect(0.0, top, key_width, row, OUT_OF_RANGE_SHADE)
            is_c = pitch % OCTAVE == 0
            if is_c or (is_every_natural and not is_black):
                color = theme.ON_ACCENT if is_lit else theme.BACKGROUND if is_c else theme.KEY_LABEL
                self._labels.add_text(batch, pitch_name(pitch), 6.0, self.pitch_y(pitch) + 4.0, color, ratio)
        if notes.range_low is not None:
            top = self.pitch_y(notes.range_high) - row / 2
            bottom = self.pitch_y(notes.range_low) + row / 2
            batch.add_rect(LABEL_COLUMN_WIDTH - RANGE_STRIP_WIDTH - 1.0, top, RANGE_STRIP_WIDTH, bottom - top,
                           theme.SKY, 1.5)

    def _current_bar(self, now: float) -> int:
        """The bar sounding now (-1 if none)."""
        notes = self.voice_notes
        position = int(np.searchsorted(notes.starts, now, side="right")) - 1
        return position if position >= 0 and now < notes.ends[position] else -1

    def _add_bars(self, batch: QuadBatch, plot: QRectF, now: float, start: float, end: float, seconds_to_x: float,
                  current_bar: int) -> None:
        notes = self.voice_notes
        if not len(notes):
            return
        visible = np.flatnonzero((notes.ends >= start) & (notes.starts <= end))
        if not len(visible):
            return
        bar_height = max(MIN_BAR_HEIGHT, self.row_height() * BAR_FILL)
        lefts = plot.left() + (notes.starts[visible] - start) * seconds_to_x
        rights = trim_repeated_notes(lefts, plot.left() + (notes.ends[visible] - start) * seconds_to_x,
                                     notes.pitches[visible], 2.0)
        centers = np.array([self.pitch_y(int(pitch)) for pitch in notes.pitches[visible]])
        rects = np.column_stack([lefts, centers - bar_height / 2, np.maximum(rights - lefts, 2.0),
                                 np.full(len(visible), bar_height)])
        line_numbers = notes.lines[visible] if len(notes.lines) == len(notes) else np.zeros(len(visible))
        count = int(line_numbers.max()) if len(line_numbers) else 0
        shades = line_shades(self.note_color, count)
        for line in np.unique(line_numbers):
            waiting = QColor(shades[int(line) - 1] if line > 0 else self.note_color)
            waiting.setAlpha(140)
            batch.add_shapes(rects[line_numbers == line], premultiplied(waiting), radius=min(4.0, bar_height / 2))
        if count:
            # With lines several sound at once: each one with its full tone while it sounds.
            sounding = (notes.starts[visible] <= now) & (now < notes.ends[visible])
            for row in np.flatnonzero(sounding):
                color = shades[int(line_numbers[row]) - 1] if line_numbers[row] > 0 else self.note_color
                batch.add_shapes(rects[row][None, :], premultiplied(color), radius=min(4.0, bar_height / 2))
            return
        if current_bar in visible:
            row = int(np.flatnonzero(visible == current_bar)[0])
            glow = rects[row].copy()
            glow[0] -= 2.0
            glow[1] -= 2.0
            glow[2] += 4.0
            glow[3] += 4.0
            batch.add_shapes(glow[None, :], premultiplied(theme.PLAYHEAD), radius=min(6.0, glow[3] / 2))
            batch.add_shapes(rects[row][None, :], premultiplied(self.note_color), radius=min(4.0, bar_height / 2))

    @staticmethod
    def _segment_rects(xs: np.ndarray, ys: np.ndarray, is_drawn: np.ndarray, thickness: float) -> np.ndarray:
        """A thin rectangle for each span between 2 points (i and i + 1) that `is_drawn` marks."""
        x0, x1 = xs[:-1][is_drawn], xs[1:][is_drawn]
        y0, y1 = ys[:-1][is_drawn], ys[1:][is_drawn]
        tops = np.minimum(y0, y1) - thickness / 2
        heights = np.abs(y1 - y0) + thickness
        return np.column_stack([x0, tops, np.maximum(x1 - x0, 1.0), heights])

    def _add_curve(self, batch: QuadBatch, plot: QRectF, start: float, end: float, seconds_to_x: float) -> None:
        """The curve as spans: between 2 voiced points, a thin rectangle going from one to the other."""
        times, values = self.curve.window(start, end)
        if len(times) < 2:
            return
        shifted = values + self.voice_notes.curve_shift
        xs = plot.left() + (times - start) * seconds_to_x
        ys = np.array([self.pitch_y(value) if np.isfinite(value) else np.nan for value in shifted])
        is_drawn = np.isfinite(ys[:-1]) & np.isfinite(ys[1:])
        if not is_drawn.any():
            return
        batch.add_shapes(self._segment_rects(xs, ys, is_drawn, CURVE_THICKNESS), premultiplied(CURVE_COLOR),
                         radius=CURVE_THICKNESS / 2)

    def my_voice_placement(self, times: np.ndarray, midis: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Where each reading is drawn and how many cents it is off the bar sounding at that instant (NaN if none
        sounds): the pitch goes in the octave of the bar or, without a bar, in the one closest to the middle of the
        grid."""
        notes = self.voice_notes
        center = (notes.grid_low + notes.grid_high) / 2
        targets = np.full(len(times), np.nan)
        if len(notes):
            position = np.searchsorted(notes.starts, times, side="right") - 1
            is_sounding = (position >= 0) & (times < notes.ends[np.maximum(position, 0)])
            targets[is_sounding] = notes.pitches[position[is_sounding]]
        reference = np.where(np.isnan(targets), center, targets)
        shown = midis + OCTAVE * np.round((reference - midis) / OCTAVE)
        return shown, (shown - targets) * 100.0

    def _add_my_voice(self, batch: QuadBatch, plot: QRectF, start: float, end: float, seconds_to_x: float) -> None:
        """My voice: the microphone line, green where it is within the tolerance of the bar, red where not and white
        without a bar; silences (NaN) and long gaps break it."""
        first = bisect_left(self._my_voice_times, start - MY_VOICE_GAP_SECONDS)
        last = bisect_right(self._my_voice_times, end + MY_VOICE_GAP_SECONDS)
        if last - first < 2:
            return
        times = np.array(self._my_voice_times[first:last])
        shown, cents = self.my_voice_placement(times, np.array(self._my_voice_midis[first:last]))
        xs = plot.left() + (times - start) * seconds_to_x
        ys = np.array([self.pitch_y(value) if np.isfinite(value) else np.nan for value in shown])
        is_drawn = np.isfinite(ys[:-1]) & np.isfinite(ys[1:]) & (np.diff(times) <= MY_VOICE_GAP_SECONDS)
        if not is_drawn.any():
            return
        segment_cents = cents[1:]
        is_in_tune = np.abs(segment_cents) <= TOLERANCE_CENTS
        for color, is_color in ((theme.SUCCESS, is_in_tune), (theme.DANGER, ~is_in_tune & ~np.isnan(segment_cents)),
                                (theme.TEXT, np.isnan(segment_cents))):
            mask = is_drawn & is_color
            if mask.any():
                batch.add_shapes(self._segment_rects(xs, ys, mask, MY_VOICE_THICKNESS), premultiplied(color),
                                 radius=MY_VOICE_THICKNESS / 2)

    def _add_lyrics(self, batch: QuadBatch, plot: QRectF, now: float, start: float, end: float, seconds_to_x: float,
                    ratio: float, is_on_bars: bool = True) -> None:
        """First the syllables that fit are chosen (and added to the atlas) and then drawn: the atlas can grow with
        the new ones and the coordinates are taken at its final size."""
        notes = self.voice_notes
        first = max(0, int(np.searchsorted(self._syllable_starts, start, side="left")) - 1)
        last = int(np.searchsorted(self._syllable_starts, end, side="right"))
        strip_baseline = plot.bottom() - 7.0
        bar_height = max(MIN_BAR_HEIGHT, self.row_height() * BAR_FILL)
        right_edges: dict[float, float] = {}
        placed: list[tuple[str, float, float, QColor]] = []
        for syllable in self.syllables[first:last]:
            x = plot.left() + (syllable.start - start) * seconds_to_x
            is_current = syllable.start <= now < syllable.end
            color = theme.ACCENT_TEXT if is_current else theme.TEXT_MUTED
            position = int(np.searchsorted(notes.starts, syllable.start + SYLLABLE_ONSET_TOLERANCE, side="right")) - 1
            is_on_bar = is_on_bars and position >= 0 and syllable.start < notes.ends[position]
            baseline = (self.pitch_y(int(notes.pitches[position])) - bar_height / 2 - 4.0) if is_on_bar \
                else strip_baseline
            if not is_current and x < right_edges.get(baseline, -np.inf) + SYLLABLE_GAP:
                continue
            right_edges[baseline] = x + self._lyrics.entry(syllable.text, color, ratio).logical_width
            placed.append((syllable.text, x, baseline, color))
        for syllable_text, x, baseline, color in placed:
            self._lyrics.add_text(batch, syllable_text, x, baseline, color, ratio)


class VoiceWidget(VoiceScene, ScrollingCanvas):
    """The voice in its QRhi widget."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        ScrollingCanvas.__init__(self, parent)
        self._init_voice(clock)


class OffscreenVoice(VoiceScene, OffscreenSurface):
    """The voice offscreen (viewer engine)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_voice(self.offscreen_clock)
