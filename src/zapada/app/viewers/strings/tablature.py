"""Generic Tablature viewer: any part with pitches read on a fretted string instrument.

The notes arrive already placed on the neck (`zapada.instruments.tablature`). The drawing is a GPU scene like the
roll: lanes per string, the playhead fixed at the same fraction of the width as the roll, each note with
its fret and a duration line; it is drawn in its QRhi widget and offscreen with the viewer engine.
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.gpu import ImageSink, QuadBatch, TextAtlas, add_note_outlines, premultiplied
from zapada.app.ui.live_text import translate
from zapada.app.viewers.note_index import pitch_class_name
from zapada.app.viewers.roll_lane import RollLane, build_roll_lane_notes
from zapada.app.viewers.scrolling_scene import ScrollingCanvas, ScrollingScene
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.tablature import TabNotes

DEFAULT_TAB_WINDOW_SECONDS = 6.0
LABEL_COLUMN_WIDTH = 34


def string_roll_labels(strings, values, string_count: int) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(label, detail) of each note in the roll: the fret (or the finger) inside the block and the string as the
    player numbers it (1 the highest), for the tooltip."""
    labels = tuple(str(int(value)) for value in values)
    details = tuple(str(string_count - int(string)) for string in strings)
    return labels, details


def describe_fret(fret: str, string: str) -> str:
    return translate("RollLane", "String {string}, fret {fret}").format(string=string, fret=fret)


def describe_finger(finger: str, string: str) -> str:
    return translate("RollLane", "String {string}, finger {finger}").format(string=string, finger=finger)
LANE_MARGIN = 22
NOTE_HEIGHT = 18
NOTE_PADDING = 5
DURATION_THICKNESS = 4


class TablatureScene(ScrollingScene, RollLaneScene):
    """Lanes of the strings (the highest on top, as a tablature reads) and the notes passing the playhead. Not a
    widget: it uses width(), height(), devicePixelRatioF() and update() of its surface."""

    label_column_width = LABEL_COLUMN_WIDTH

    def _init_tablature(self, clock: PlaybackClock) -> None:
        self._init_scrolling(clock, DEFAULT_TAB_WINDOW_SECONDS)
        self.tab_notes = TabNotes()
        self.tuning: tuple[int, ...] = ()
        self.note_color = QColor(theme.ACCENT)
        self.roll_lane = RollLane("tablature")
        self.roll_lane.fingering_text = describe_fret
        self.notes_mode = ""
        font = QFont()
        font.setPixelSize(12)
        font.setBold(True)
        self._frets = TextAtlas(font, "tab.frets")

    def set_tab(self, tab_notes: TabNotes, tuning: tuple[int, ...]) -> None:
        self.tab_notes = tab_notes
        self.tuning = tuning
        self._refresh_roll()
        self.data_changed()

    def _refresh_roll(self) -> None:
        notes = self.tab_notes
        if not len(notes) or not self.tuning:
            pitches = np.zeros(0, dtype=np.int32)
        else:
            pitches = np.asarray(self.tuning, dtype=np.int32)[notes.strings] + notes.frets
        velocities = notes.velocities if len(notes.velocities) == len(notes) else None
        labels, details = string_roll_labels(notes.strings, notes.frets, len(self.tuning))
        self.roll_lane.set_notes(build_roll_lane_notes(
            notes.starts, notes.ends, pitches, np.zeros(len(notes), dtype=np.int32), (self.note_color,), velocities,
            labels=labels, details=details))

    def roll_rect(self) -> QRectF:
        return QRectF(0.0, 0.0, float(self.width()), float(self.height()))

    def seek_time_at(self, x: float, y: float) -> float | None:
        """The time a click seeks to: that of the piano roll in Scroll or Falling; on the tablature, by x."""
        if not self.notes_mode:
            return super().seek_time_at(x, y)
        return self.roll_lane.time_at_point(x, y, self.roll_rect(), self.clock.now(), self.window_seconds)

    def set_note_color(self, color: QColor) -> None:
        self.note_color = QColor(color)
        self._refresh_roll()
        self.update()

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def lane_y(self, string: int) -> float:
        """Height of the lane of a string (index of the instrument, 0 the lowest, which goes at the bottom)."""
        count = len(self.tuning)
        top, bottom = LANE_MARGIN, max(LANE_MARGIN + 1.0, self.height() - LANE_MARGIN)
        if count < 2:
            return (top + bottom) / 2
        return bottom - string * (bottom - top) / (count - 1)

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
        ratio = self.devicePixelRatioF()
        if self.notes_mode:
            self.roll_lane.paint(batch, renderer, self.roll_rect(), self.clock.now(), self.window_seconds, ratio)
            return
        width, height = float(self.width()), float(self.height())
        plot = self.plot_rect()
        now = self.clock.now()
        start, end = self.visible_window()
        seconds_to_x = plot.width() / (end - start)
        for string in range(len(self.tuning)):
            y = self.lane_y(string)
            batch.add_rect(plot.left(), y - 0.5, plot.width(), 1.0, theme.BORDER_STRONG)
        self._add_notes(batch, plot, now, start, end, seconds_to_x, ratio)
        # The column of string names goes over the notes: a note entering or leaving by the left edge passes under it,
        # as in a window, instead of covering the name ("E12").
        batch.add_rect(0.0, 0.0, LABEL_COLUMN_WIDTH, height, theme.SURFACE)
        for string, midi in enumerate(self.tuning):
            self._frets.add_text(batch, pitch_class_name(midi), 12.0, self.lane_y(string) + 4.0, theme.TEXT_MUTED,
                                 ratio)
        playhead_x = plot.left() + (now - start) * seconds_to_x
        batch.add_rect(playhead_x - 1.0, 0.0, 2.0, height, theme.DANGER)
        batch.add_rect(0.0, height - 1.0, width, 1.0, theme.GRID_LINE)
        self._frets.register(renderer)

    def _add_notes(self, batch: QuadBatch, plot: QRectF, now: float, start: float, end: float, seconds_to_x: float,
                   ratio: float) -> None:
        notes = self.tab_notes
        if not len(notes) or not self.tuning:
            return
        visible = np.flatnonzero((notes.ends >= start) & (notes.starts <= end))
        sounding_color = QColor(self.note_color)
        waiting_color = QColor(self.note_color)
        waiting_color.setAlpha(150)
        trail_color = QColor(self.note_color)
        trail_color.setAlpha(70)
        for position in visible:
            note_start, note_end = float(notes.starts[position]), float(notes.ends[position])
            x0 = plot.left() + (note_start - start) * seconds_to_x
            x1 = plot.left() + (note_end - start) * seconds_to_x
            y = self.lane_y(int(notes.strings[position]))
            is_sounding = note_start <= now < note_end
            label = str(int(notes.frets[position]))
            entry_width = self._frets.entry(label, theme.ON_ACCENT, ratio).logical_width
            box_width = entry_width + 2 * NOTE_PADDING
            if x1 > x0 + box_width:
                batch.add_rect(x0 + box_width / 2, y - DURATION_THICKNESS / 2, x1 - x0 - box_width / 2,
                               DURATION_THICKNESS, trail_color, DURATION_THICKNESS / 2)
            left = x0 - box_width / 2
            # A chip cut in half at an edge would read as another fret ("2" for "12"): only whole chips are drawn.
            if left < plot.left() or left + box_width > plot.right():
                continue
            chip = np.array([[left, y - NOTE_HEIGHT / 2, box_width, NOTE_HEIGHT]])
            add_note_outlines(batch, chip, radius=4.0)
            batch.add_shapes(chip, premultiplied(sounding_color if is_sounding else waiting_color), radius=4.0)
            self._frets.add_text(batch, label, left + NOTE_PADDING, y + 4.5, theme.ON_ACCENT, ratio)


class TablatureWidget(TablatureScene, ScrollingCanvas):
    """The tablature in its QRhi widget: click to seek, wheel to zoom the time."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        ScrollingCanvas.__init__(self, parent)
        self._init_tablature(clock)

    def sizeHint(self) -> QSize:
        return QSize(880, 220)


class OffscreenTablature(TablatureScene, OffscreenSurface):
    """The tablature offscreen (viewer engine)."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_tablature(self.offscreen_clock)
