"""The bottom lane of the string viewers: the tablature, the suggested strum, the notes with string and finger, or
the roll in Scroll, with the chord names over it."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor

from zapada.app.ui import theme
from zapada.app.ui.gpu import ImageSink, QuadBatch, TextAtlas, premultiplied
from zapada.app.ui.live_text import translate
from zapada.app.viewers.note_index import overlapping_positions, pitch_class_name, pitch_name
from zapada.app.viewers.strings.string_layout import (
    DOT_INK,
    LANE_ROW_SPACING,
    MARGIN,
    MIN_CHORD_NAME_GAP,
    NOTE_LANE,
    NOTES,
    PAST_SHADE,
    STRUM_LANE,
    TAB_LINE,
    TAB_MAX_STRING_GAP,
    TAB_NOTE_HEIGHT,
    TAB_NOTE_PADDING,
    TABLATURE_LANE,
)
from zapada.instruments.string_notes import chord_at_event


class LaneBoxes:
    """The notes of a lane gathered to draw them in 2 calls (trails and boxes) with their text on top: drawing box by
    box cost about 5 ms per frame in a dense part."""

    def __init__(self, color: QColor, fill: QColor, radius: float) -> None:
        trail = QColor(color)
        trail.setAlpha(70)
        self._trail = premultiplied(trail)
        self._sounding = premultiplied(color)
        self._fill = premultiplied(fill)
        self._radius = radius
        self._trails: list[tuple[float, float, float, float]] = []
        self._boxes: list[tuple[float, float, float, float]] = []
        self._box_colors: list[tuple[float, float, float, float]] = []
        self._labels: list[tuple[str, float, float, QColor]] = []

    def add_trail(self, x: float, y: float, width: float, height: float) -> None:
        self._trails.append((x, y, width, height))

    def add_box(self, x: float, y: float, width: float, height: float, is_sounding: bool) -> None:
        self._boxes.append((x, y, width, height))
        self._box_colors.append(self._sounding if is_sounding else self._fill)

    def add_label(self, text: str, x: float, baseline: float, ink: QColor) -> None:
        self._labels.append((text, x, baseline, ink))

    def paint(self, batch: QuadBatch, atlas: TextAtlas, ratio: float) -> None:
        if self._trails:
            batch.add_shapes(np.array(self._trails), self._trail, radius=2.0)
        if self._boxes:
            batch.add_shapes(np.array(self._boxes), np.array(self._box_colors), radius=self._radius)
        for text, x, baseline, ink in self._labels:
            atlas.add_text(batch, text, x, baseline, ink, ratio)


class StringLaneScene:
    """The lane part of `StringViewerScene`: it reads the scene state and adds its shapes to the batch."""

    def _paint_roll_lane(self, batch: QuadBatch, renderer: ImageSink, lane: QRectF, now: float, ratio: float) -> None:
        """The roll in Scroll, in the place of the lane, with the same title."""
        self._title.add_text(batch, translate("StringViewer", "Notes"), MARGIN, lane.top() - 8, theme.TEXT_MUTED, ratio)
        self.roll_lane.paint(batch, renderer, lane, now, self.window_seconds, ratio)

    def _paint_lane(self, batch: QuadBatch, lane: QRectF, now: float, ratio: float) -> None:
        caption = {TABLATURE_LANE: translate("StringViewer", "Tablature"),
                   STRUM_LANE: translate("StringViewer", "Strum"),
                   NOTE_LANE: translate("StringViewer", "Notes")}[self.lane]
        self._title.add_text(batch, caption, MARGIN, lane.top() - 8, theme.TEXT_MUTED, ratio)
        if self.lane == STRUM_LANE:
            arrows = translate("StringViewer", "Arrow down: towards the floor. Arrow up: towards your face.")
            self._title.add_text(batch, arrows,
                                 MARGIN + 70, lane.top() - 8, theme.TEXT_FAINT, ratio)
        batch.add_rect(lane.left(), lane.top(), lane.width(), lane.height(), theme.ROLL_BLACK_ROW)
        start, end = self.visible_window()
        seconds_to_x = lane.width() / (end - start)
        playhead = lane.left() + (now - start) * seconds_to_x
        # What was already played stays in a dimmed band; what sounds is drawn on top with its color.
        batch.add_rect(lane.left(), lane.top(), playhead - lane.left(), lane.height(), PAST_SHADE)
        if self.lane == TABLATURE_LANE:
            self._paint_tab_lane(batch, lane, now, start, end, seconds_to_x, ratio)
        elif self.lane == STRUM_LANE:
            self._paint_strum_lane(batch, lane, now, start, end, seconds_to_x, ratio)
        else:
            self._paint_note_lane(batch, lane, now, start, end, seconds_to_x, ratio)
        batch.add_rect(playhead - 1.0, lane.top(), 2.0, lane.height(), theme.DANGER)

    def _visible_notes(self, start: float, end: float) -> np.ndarray:
        notes = self.scene.notes
        return overlapping_positions(notes.starts, notes.ends, notes.longest, start, end, is_inclusive=True)

    def _paint_chord_names(self, batch: QuadBatch, lane: QRectF, start: float, end: float, seconds_to_x: float,
                           ratio: float) -> None:
        """The name of the chord over the lane where it changes."""
        notes = self.scene.notes
        first = max(0, int(np.searchsorted(notes.event_starts, start, side="left")) - 1)
        last = int(np.searchsorted(notes.event_starts, end, side="right"))
        previous = ""
        previous_x = -np.inf
        for event in range(first, last):
            reading = chord_at_event(notes, event)
            if reading is None or reading.symbol == previous:
                continue
            previous = reading.symbol
            x = lane.left() + (float(notes.event_starts[event]) - start) * seconds_to_x
            # In an arpeggio the chord changes note by note: only the one not overlapping the previous is written.
            if x >= lane.left() and x - previous_x >= MIN_CHORD_NAME_GAP:
                previous_x = x
                batch.add_rect(x, lane.top() + 4, 1.5, 18, theme.BORDER_STRONG)
                self._title.add_text(batch, self._chord_text(reading.symbol), x + 5, lane.top() + 17, theme.TEXT_MUTED,
                                     ratio)

    def _paint_tab_lane(self, batch: QuadBatch, lane: QRectF, now: float, start: float, end: float,
                        seconds_to_x: float, ratio: float) -> None:
        strings = len(self.scene.tuning)
        if not strings:
            return
        top, bottom = lane.top() + 34, lane.bottom() - 14
        gap = min(TAB_MAX_STRING_GAP, (bottom - top) / max(1, strings - 1))
        top += ((bottom - top) - gap * (strings - 1)) / 2  # in a tall lane, the lines stay in the middle
        ys = [top + (strings - 1 - string) * gap for string in range(strings)]
        batch.add_shapes(np.array([[lane.left(), y - 0.5, lane.width(), 1.0] for y in ys]), premultiplied(TAB_LINE))
        self._paint_chord_names(batch, lane, start, end, seconds_to_x, ratio)
        notes = self.scene.notes
        boxes = LaneBoxes(self.color, theme.ROLL_BLACK_ROW, 4.0)
        for index in self._visible_notes(start, end):
            note_start, note_end = float(notes.starts[index]), float(notes.ends[index])
            x0 = lane.left() + (note_start - start) * seconds_to_x
            x1 = lane.left() + (note_end - start) * seconds_to_x
            y = ys[int(notes.strings[index])]
            label = str(int(notes.frets[index]))
            is_sounding = note_start <= now < note_end
            is_past = note_end <= now
            ink = DOT_INK if is_sounding else theme.TEXT_FAINT if is_past else theme.TEXT
            box = self._dot.entry(label, ink, ratio).logical_width + 2 * TAB_NOTE_PADDING
            if x1 > x0 + box / 2 and not is_past:
                boxes.add_trail(x0 + box / 2, y - 2, x1 - x0 - box / 2, 4)
            boxes.add_box(x0 - box / 2, y - TAB_NOTE_HEIGHT / 2, box, TAB_NOTE_HEIGHT, is_sounding)
            boxes.add_label(label, x0 - box / 2 + TAB_NOTE_PADDING, y + 4.5, ink)
        boxes.paint(batch, self._dot, ratio)

    def _paint_strum_lane(self, batch: QuadBatch, lane: QRectF, now: float, start: float, end: float,
                          seconds_to_x: float, ratio: float) -> None:
        strums = self.scene.strums
        self._paint_chord_names(batch, lane, start, end, seconds_to_x, ratio)
        if not len(strums):
            self._caption.add_text(batch, translate("StringViewer", "No chords to strum in this part"),
                                   lane.left() + lane.width() * 0.3, lane.center().y() + 4, theme.TEXT_FAINT, ratio)
            return
        middle = lane.top() + 28 + (lane.height() - 28) / 2
        first = int(np.searchsorted(strums.times, start - strums.unit, side="left"))
        last = int(np.searchsorted(strums.times, end, side="right"))
        for stroke in range(first, last):
            time = float(strums.times[stroke])
            x = lane.left() + (time - start) * seconds_to_x
            is_current = time <= now < time + strums.unit
            ink = self.color if is_current else theme.TEXT_FAINT if time < now else theme.TEXT
            if is_current:
                highlight = QColor(self.color)
                highlight.setAlpha(40)
                batch.add_rect(x - 16, middle - 26, 32, 52, highlight, 6.0)
            arrow = "↓" if strums.is_down[stroke] else "↑"
            self._centered(self._arrows, batch, arrow, x, middle + 9, ink, ratio)

    def _paint_note_lane(self, batch: QuadBatch, lane: QRectF, now: float, start: float, end: float,
                         seconds_to_x: float, ratio: float) -> None:
        notes = self.scene.notes
        middle = lane.top() + 22 + (lane.height() - 22) / 2
        boxes = LaneBoxes(self.color, theme.SURFACE_RAISED, 6.0)
        for index in self._visible_notes(start, end):
            y = middle + self._lane_row_offset(int(index))
            note_start, note_end = float(notes.starts[index]), float(notes.ends[index])
            x0 = lane.left() + (note_start - start) * seconds_to_x
            x1 = lane.left() + (note_end - start) * seconds_to_x
            is_sounding = note_start <= now < note_end
            is_past = note_end <= now
            string = pitch_class_name(self.scene.tuning[int(notes.strings[index])])
            if self.labels == NOTES:
                label = pitch_name(int(notes.pitches[index]))
            else:
                label = f"{string} {int(notes.fingers[index])}"
            ink = DOT_INK if is_sounding else theme.TEXT_FAINT if is_past else theme.TEXT
            box = self._dot.entry(label, ink, ratio).logical_width + 2 * TAB_NOTE_PADDING
            if x1 > x0 + box and not is_past:
                boxes.add_trail(x0 + box, y - 2, x1 - x0 - box, 4)
            boxes.add_box(x0, y - 13, box, 26, is_sounding)
            boxes.add_label(label, x0 + TAB_NOTE_PADDING, y + 4.5, ink)
        boxes.paint(batch, self._dot, ratio)

    def _lane_row_offset(self, index: int) -> float:
        """The bowed strings stack the double stop under the note of the line; the bass goes in a single row."""
        if not self.is_bowed:
            return 0.0
        notes = self.scene.notes
        event = int(np.searchsorted(notes.event_first, index, side="right")) - 1
        size = int(notes.event_first[event + 1] - notes.event_first[event])
        return (index - int(notes.event_first[event]) - (size - 1) / 2) * LANE_ROW_SPACING

    @staticmethod
    def _centered(atlas: TextAtlas, batch: QuadBatch, text: str, x: float, baseline: float, color: QColor,
                  ratio: float) -> None:
        width = atlas.entry(text, color, ratio).logical_width
        atlas.add_text(batch, text, x - width / 2, baseline, color, ratio)
