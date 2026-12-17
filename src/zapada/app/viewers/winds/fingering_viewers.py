"""Wind and bellows viewers: Keys (saxophones and other woodwinds), Valves (trumpet and other
valve brass), Slide (trombones), Harmonica, Bandoneon, Button accordion and Piano accordion.

Each viewer is a scene of the viewer engine: on top the panel with the big note and the diagram of the instrument with
what is pressed lit (`fingering_diagrams`, `FingeringPanel`), at the bottom the time lane passing the playhead
(`time_lane`: `ChipLane` on the winds, `TimeLane` on the button ones). The panel only changes with the note, so it is
painted with QPainter into an image uploaded to the GPU once per note; the lane is rectangles of a `QuadBatch`, like the
tablature. A section split into lines stacks one panel per line on the left and one lane row per line on the right. The
same scene is drawn offscreen, given a time (`OffscreenFingering`), for the video export.

`FingeringViewers` gathers them all: their widgets and options (the instrument the part is read with, Written or Concert
pitch and the harmonica key, saved per work in view.json), builds the fingering line of each one (`fingering_lines`)
and the notice of its bar.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QLocale, QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.bar_help import explain
from zapada.app.ui.bar_layout import Zone
from zapada.app.ui.controls import ChipButton, FittedComboBox, SegmentedControl
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.gpu import LAYER_FORMAT, ImageSink, QuadBatch
from zapada.app.ui.live_text import bind_call, on_language_change, relabel_combo, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.zone_bar import set_zone
from zapada.app.viewers.approach_cues import CueSpot, RingTargets, paint_cues
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.part_split import FALLING_PART, MAIN_PART, PartSplitScene, PartSpot
from zapada.app.viewers.roll_lane import FALLING, RollLane, RollNotes, build_roll_lane_notes, line_shades
from zapada.app.viewers.scrolling_scene import ScrollingCanvas, ScrollingScene
from zapada.app.viewers.song_viewer_options import ZoomOptions
from zapada.app.viewers.time_lane import ChipLane, LaneNotes, LaneRow, TimeLane
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.app.viewers.winds.button_tablature import (
    build_lane_notes,
    build_ring_targets,
    piano_accordion_color,
    piano_accordion_label,
)
from zapada.app.viewers.winds.fingering_diagrams import (
    PanelContext,
    cue_places,
    direction_color,
    harmonica_text,
    paint_panel,
    valves_text,
)
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    BUTTON_VIEWERS,
    FINGERING_VIEWERS,
    HARMONICA_VIEWER,
    HARMONICS_ON,
    HARMONICS_VIEWERS,
    OPTION_HARMONICS,
    OPTION_INSTRUMENT,
    OPTION_KEY,
    OPTION_PITCH,
    OPTION_ROWS,
    OPTION_SYSTEM,
    PIANO_ACCORDION_VIEWER,
    PITCH_CONCERT,
    PITCH_MODES,
    PITCH_WRITTEN,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    BandoneonStep,
    BrassStep,
    ButtonAccordionStep,
    FingeringLine,
    FingeringStep,
    HarmonicaStep,
    PianoAccordionStep,
    WoodwindStep,
    build_bandoneon_line,
    build_brass_line,
    build_button_accordion_line,
    build_harmonica_line,
    build_piano_accordion_line,
    build_woodwind_line,
    melody_notes,
    resolve_instrument,
    sounding_melody,
    suggest_key,
    viewer_instruments,
)
from zapada.audio.note_brightness import read_note_brightness
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments import button_accordion
from zapada.instruments.harmonica import KEY_NAMES
from zapada.instruments.notes import format_note
from zapada.transcription.glides import GlidePaths, join_glide_paths
from zapada.works.view_state import NOTES_OPTION

DEFAULT_WINDOW_SECONDS = 6.0
PANEL_CACHE_SIZE = 48
# With a section in lines: the share of the width for the panels and their maximum proportion (width over height).
STACKED_PANEL_SHARE = 0.42
STACKED_PANEL_ASPECT = 2.4
# Falling with lines: what is left to each stacked panel and the minimum of the top roll.
FALLING_ROW_BAND = 96.0
FALLING_MIN_ROLL = 110.0
MIN_PANEL_HEIGHT = 130.0  # the least the instrument panel keeps when its lane is dragged taller
MIN_LANE_HEIGHT = 60.0
FALLING_PANEL_WIDTH = 340.0
# Viewers that transpose and have the Written or Concert pitch option.
PITCH_MODE_VIEWERS = (WOODWIND_VIEWER, VALVES_VIEWER)


def lane_label(viewer: str, context: PanelContext, step: FingeringStep) -> str:
    """The lane text: the note on the woodwinds, the valves, the position, the hole or the notes of the chord."""
    if isinstance(step, WoodwindStep):
        midi = step.shown if context.pitch_mode == PITCH_CONCERT else step.written
        doubt = "?" if step.fingering is not None and step.fingering.is_doubtful else ""
        return format_note(midi) + doubt
    if isinstance(step, BrassStep):
        if step.fingering is None:
            return "?"
        return str(step.fingering.slide_position) if viewer == SLIDE_VIEWER else valves_text(step.fingering)
    return harmonica_text(step.option) if step.option is not None else "?"


def lane_color(context: PanelContext, step) -> QColor:
    if not step.is_covered:
        return theme.TEXT_FAINT
    return context.note_color


def panel_state(viewer: str, line: FingeringLine, seconds: float) -> FingeringStep | None:
    """The step the panel shows: the one sounding, None while nothing sounds. A coming step is never drawn on the
    panel: only its approach cue closes onto the diagram (`fingering_cue_targets`)."""
    if viewer in BUTTON_VIEWERS:
        sounding = line.sounding_notes(seconds)
        if not sounding:
            return None
        latest = max(step for step, _ in sounding)
        notes = tuple(line.steps[step].notes[position] for step, position in sorted(sounding))
        if viewer == BANDONEON_VIEWER:
            return BandoneonStep(notes, line.steps[latest].direction)
        if viewer == PIANO_ACCORDION_VIEWER:
            return PianoAccordionStep(notes)
        return ButtonAccordionStep(notes)
    position = line.sounding_index(seconds)
    return line.steps[position] if position >= 0 else None


def step_cue_places(viewer: str, step: FingeringStep) -> list[tuple]:
    """The spots of the diagram a step's cue closes onto (see `cue_places`): the keys its fingering presses (fully or
    half), its valves and trigger, its slide position or its hole; none for a note without a fingering, or an open one
    on the valves (nothing to press)."""
    if isinstance(step, WoodwindStep):
        fingering = step.fingering
        return [] if fingering is None else [("key", key) for key in sorted(fingering.keys | fingering.half)]
    if isinstance(step, BrassStep):
        fingering = step.fingering
        if fingering is None:
            return []
        if viewer == SLIDE_VIEWER:
            return [("position", fingering.slide_position)]
        return [("valve", valve) for valve in fingering.valves] + ([("trigger",)] if fingering.trigger else [])
    if isinstance(step, HarmonicaStep):
        return [] if step.option is None else [("hole", step.option.hole)]
    return []


def fingering_cue_targets(viewer: str, line: FingeringLine) -> RingTargets:
    """The cues of a line, by start: one per button of each note on the bandoneon and the accordions, one per spot of
    each step's fingering on the other winds."""
    if viewer in BUTTON_VIEWERS:
        return build_ring_targets(viewer, line)
    starts, places = [], []
    for start, step in zip(line.starts.tolist(), line.steps, strict=True):
        for place in step_cue_places(viewer, step):
            starts.append(start)
            places.append(place)
    return RingTargets(np.array(starts, dtype=np.float64), tuple(places))


@dataclass(frozen=True)
class FingeringRow:
    """A line shown in the viewer (Trumpet 2) or the whole part (without a name): its name, its line and its context."""

    name: str
    line: FingeringLine
    context: PanelContext


def build_chip_lane_notes(viewer: str, rows: tuple[FingeringRow, ...]) -> LaneNotes:
    """The chips of the wind lane: one row per line, and per step its label and its color."""
    indexes, starts, ends, labels, colors = [], [], [], [], []
    for row_index, row in enumerate(rows):
        for position, step in enumerate(row.line.steps):
            indexes.append(row_index)
            starts.append(float(row.line.starts[position]))
            ends.append(float(row.line.ends[position]))
            labels.append(lane_label(viewer, row.context, step))
            colors.append(QColor(lane_color(row.context, step)).rgba())
    return LaneNotes(tuple(LaneRow(row.name, 0, position) for position, row in enumerate(rows)),
                     np.array(indexes, dtype=np.int32), np.array(starts, dtype=np.float64),
                     np.array(ends, dtype=np.float64), tuple(labels), tuple(colors))


def roll_pitch(context: PanelContext, step) -> int:
    """The height of a note in the roll: the pitch the viewer shows, written in Written pitch on the transposing
    instruments."""
    if isinstance(step, WoodwindStep | BrassStep) and context.pitch_mode == PITCH_WRITTEN:
        return step.written
    return step.shown


def roll_label(viewer: str, context: PanelContext, step: FingeringStep) -> str:
    """What is written inside the block: the lane text without the "?" of an uncovered note (empty block)."""
    if isinstance(step, BrassStep | HarmonicaStep) and not step.is_covered:
        return ""
    return lane_label(viewer, context, step)


def roll_harmonic(step: FingeringStep) -> int:
    """The harmonic number of a brass note (the lip guide), 0 on the other instruments or uncovered notes."""
    return step.fingering.partial if isinstance(step, BrassStep) and step.fingering is not None else 0


def build_fingering_roll_notes(viewer: str, rows: tuple[FingeringRow, ...]) -> RollNotes:
    """The notes of the part for the roll: one line per row (a tone of the part color each, named as the row), at
    the pitch the viewer shows and with the fingering of each note; the chords of the button viewers add one note per
    button, with its number and, on the bandoneon, the color of the bellows direction."""
    starts, ends, pitches, lines, labels, harmonics, colors = [], [], [], [], [], [], []
    glides: list[GlidePaths] = []
    for row_index, row in enumerate(rows):
        line = row.line
        if viewer in BUTTON_VIEWERS:
            notes = [note for step in line.steps for note in step.notes]
            starts.extend(line.note_starts)
            ends.extend(line.note_ends)
            pitches.extend(note.shown for note in notes)
            lines.extend([row_index] * len(notes))
            if viewer == BANDONEON_VIEWER:
                labels.extend(str(note.choice.chosen.number) for note in notes)
                colors.extend(direction_color(note.choice.chosen.direction).rgba() for note in notes)
            elif viewer == PIANO_ACCORDION_VIEWER:
                # A key of the treble keyboard is its place in the roll: only the bass buttons carry a name.
                labels.extend(piano_accordion_label(note) if note.is_left else "" for note in notes)
                colors.extend(piano_accordion_color(note) for note in notes)
            else:
                labels.extend(str(note.button.number) for note in notes)
                colors.extend([0] * len(notes))
            harmonics.extend([0] * len(notes))
        else:
            row_pitches = [roll_pitch(row.context, step) for step in line.steps]
            starts.extend(line.starts)
            ends.extend(line.ends)
            pitches.extend(row_pitches)
            lines.extend([row_index] * len(line.steps))
            if len(line.glides):
                glides.append(line.glides.follow_notes(line.starts, line.ends, np.asarray(row_pitches)))
            labels.extend(roll_label(viewer, row.context, step) for step in line.steps)
            harmonics.extend(roll_harmonic(step) for step in line.steps)
            colors.extend([0] * len(line.steps))
    tones = line_shades(rows[0].context.note_color, len(rows)) if rows else ()
    return build_roll_lane_notes(starts, ends, pitches, lines, tones, labels=labels, harmonics=harmonics,
                                 colors=colors, titles=tuple(row.name for row in rows),
                                 glides=join_glide_paths(glides))


def describe_fingering(viewer: str, label: str, _detail: str) -> str:
    """The tooltip line of a fingering, in the words of each instrument."""
    if viewer == VALVES_VIEWER:
        return translate("RollLane", "Valves {fingering}").format(fingering=label)
    if viewer == SLIDE_VIEWER:
        return translate("RollLane", "Slide position {fingering}").format(fingering=label)
    if viewer == HARMONICA_VIEWER:
        return translate("RollLane", "Hole {fingering}").format(fingering=label)
    if viewer == PIANO_ACCORDION_VIEWER:
        return translate("RollLane", "Bass button {fingering}").format(fingering=label)
    return translate("RollLane", "Button {fingering}").format(fingering=label)


class FingeringPanel:
    """The instrument panel of a line (the big note and the diagram with what is pressed): it only changes with the
    note, so it is painted with QPainter into an image per step and size, cached."""

    def __init__(self, key: str) -> None:
        self.key = key
        self.version = 0
        self._cache: OrderedDict[tuple, QImage] = OrderedDict()
        self._shown: tuple | None = None
        self._image = QImage()

    def clear(self) -> None:
        self._cache.clear()

    def image(self, viewer: str, line: FingeringLine, context: PanelContext, width: int, height: int, ratio: float,
              seconds: float) -> QImage:
        """The panel of instant `seconds`: from the cache if that step was already painted at that size."""
        step = panel_state(viewer, line, seconds)
        key = (step, width, height, ratio, context, QLocale().name(), theme.revision())
        if key == self._shown:
            return self._image
        image = self._cache.get(key)
        if image is None:
            image = QImage(max(1, round(width * ratio)), max(1, round(height * ratio)), LAYER_FORMAT)
            image.setDevicePixelRatio(ratio)
            image.fill(theme.BACKGROUND)
            painter = QPainter(image)
            paint_panel(painter, QRectF(0, 0, width, height), context, step)
            painter.end()
            self._cache[key] = image
            if len(self._cache) > PANEL_CACHE_SIZE:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(key)
        self._shown = key
        self._image = image
        self.version += 1
        return image

    def paint(self, batch: QuadBatch, renderer: ImageSink, rect: QRectF, viewer: str, line: FingeringLine,
              context: PanelContext, ratio: float, seconds: float) -> None:
        if rect.width() < 1 or rect.height() < 1:
            return
        image = self.image(viewer, line, context, round(rect.width()), round(rect.height()), ratio, seconds)
        renderer.set_image(self.key, image, self.version)
        batch.add_image(self.key, rect.left(), rect.top(), round(rect.width()), round(rect.height()))


class FingeringScene(ScrollingScene, RollLaneScene, PartSplitScene):
    """A fingering viewer: the instrument panel (`FingeringPanel`) and its time lane (`time_lane`, with the
    `TimeLane` interface), kept apart so the lane can change without touching the panel. With a section split into
    lines, one panel per line on the left (the highest on top) and one lane row per line on the right. Not a widget:
    it uses width(), height(), devicePixelRatioF() and update() of its surface (the QRhi widget or the offscreen
    surface)."""

    def _init_fingering(self, viewer: str, clock: PlaybackClock) -> None:
        self.viewer = viewer
        self._init_scrolling(clock, DEFAULT_WINDOW_SECONDS)
        self.line = FingeringLine()
        self.context: PanelContext | None = None
        self.rows: tuple[FingeringRow, ...] = ()
        self.has_buttons = viewer in BUTTON_VIEWERS
        self.time_lane = TimeLane(viewer) if self.has_buttons else ChipLane(viewer)
        self.roll_lane = RollLane(viewer)
        self.roll_lane.note_name = format_note
        # The woodwinds write the note in the block: their fingering is the diagram of the panel.
        if viewer != WOODWIND_VIEWER:
            self.roll_lane.fingering_text = lambda label, detail: describe_fingering(viewer, label, detail)
        self.notes_mode = ""
        self._panels = [FingeringPanel(f"{viewer}.panel")]
        # The approach cues of each shown row: (its line, the key of its places, its targets, its places).
        self._row_cues: list[tuple[FingeringLine, tuple, RingTargets, dict[tuple, CueSpot]]] = []

    def set_line(self, line: FingeringLine, context: PanelContext, show_harmonics: bool = False) -> None:
        self.line = line
        if context != self.context:
            for panel in self._panels:
                panel.clear()
        self.context = context
        self.roll_lane.show_harmonics = show_harmonics and self.viewer in HARMONICS_VIEWERS
        self._refresh_lane()
        self.data_changed()

    def set_rows(self, rows: tuple[FingeringRow, ...]) -> None:
        """The lines of the section, stacked instead of the line of the section (empty: the line of the section). The
        button viewers do not stack: none of their instruments is a section."""
        self.rows = () if self.has_buttons else tuple(rows)
        while len(self._panels) < len(self.rows):
            self._panels.append(FingeringPanel(f"{self.viewer}.panel.{len(self._panels)}"))
        self._refresh_lane()
        self.update()

    def shown_rows(self) -> tuple[FingeringRow, ...]:
        """What is drawn: the stacked lines or, if there are none, the whole part."""
        if self.rows:
            return self.rows
        return (FingeringRow("", self.line, self.context),) if self.context is not None else ()

    @property
    def lane(self) -> TimeLane | ChipLane | RollLane:
        """The lane shown: the viewer's own or, with Scroll or Falling chosen, the roll."""
        return self.roll_lane if self.notes_mode else self.time_lane

    def _refresh_lane(self) -> None:
        if self.has_buttons:
            self.time_lane.set_notes(build_lane_notes(self.viewer, self.line, self.context))
        else:
            self.time_lane.set_notes(build_chip_lane_notes(self.viewer, self.shown_rows()))
        self.roll_lane.set_notes(build_fingering_roll_notes(self.viewer, self.shown_rows()))

    def clear_color(self) -> QColor:
        return QColor(theme.BACKGROUND)

    def lane_height(self) -> float:
        share = self.part_shares.get(FALLING_PART if self.is_falling() else MAIN_PART)
        if share is None:
            return self.lane.preferred_height(self.height())
        lowest, highest = self._lane_limits()
        return min(max(lowest, self.height() * share), max(lowest, highest))

    def _lane_limits(self) -> tuple[float, float]:
        """The least and the most the lane (or, in Falling, the roll on top) can take of the height: the panel keeps
        a readable part."""
        height = float(self.height())
        if self.is_falling():
            return FALLING_MIN_ROLL, height - max(1, len(self.rows)) * FALLING_ROW_BAND
        return MIN_LANE_HEIGHT, height - MIN_PANEL_HEIGHT

    def part_spot(self) -> PartSpot | None:
        """The boundary between the panel and the lane (the lane's top edge) or, in Falling, between the roll on top and
        the panel; with a band per line the lane is beside the panels and there is no such boundary."""
        height = float(self.height())
        lowest, highest = self._lane_limits()
        if (self.rows and not self.is_falling()) or highest <= lowest:
            return None
        if self.is_falling():
            return PartSpot(FALLING_PART, Qt.Orientation.Vertical, self.row_rects()[0][1].height(), lowest, highest,
                            lambda position: position / height)
        return PartSpot(MAIN_PART, Qt.Orientation.Vertical, self.lane_rect().top(), height - highest,
                        height - lowest, lambda position: (height - position) / height)

    def is_falling(self) -> bool:
        return self.notes_mode == FALLING

    def _stacked_panel_width(self, band: float | None = None) -> float:
        band = float(self.height()) / len(self.rows) if band is None else band
        return min(float(self.width()) * STACKED_PANEL_SHARE, band * STACKED_PANEL_ASPECT)

    def row_rects(self) -> list[tuple[QRectF, QRectF]]:
        """(panel, lane row) of each row: 1 row with the panel on top and the lane below; with lines, a band per line
        with the panel on the left and its lane row on the right."""
        width, height = float(self.width()), float(self.height())
        if self.is_falling():
            # The roll falls toward the panels: the roll on top and the panel (or the stacked panels) below.
            roll = min(self.lane_height(), height)
            if self.rows:
                roll = max(FALLING_MIN_ROLL, min(roll, height - len(self.rows) * FALLING_ROW_BAND))
            roll_rect = QRectF(0.0, 0.0, width, roll)
            if not self.rows:
                return [(QRectF(0.0, roll, width, height - roll), roll_rect)]
            band = (height - roll) / len(self.rows)
            panel_width = min(float(self.width()) * STACKED_PANEL_SHARE, FALLING_PANEL_WIDTH)
            return [(QRectF(0.0, roll + row * band, panel_width, band), roll_rect) for row in range(len(self.rows))]
        if not self.rows:
            lane = min(self.lane_height(), height)
            return [(QRectF(0.0, 0.0, width, height - lane), QRectF(0.0, height - lane, width, lane))]
        band = height / len(self.rows)
        panel_width = self._stacked_panel_width()
        return [(QRectF(0.0, row * band, panel_width, band),
                 QRectF(panel_width, row * band, width - panel_width, band)) for row in range(len(self.rows))]

    def lane_rect(self) -> QRectF:
        """The whole lane: at the bottom with 1 row; right of the panels with stacked lines."""
        if not self.rows or self.is_falling():
            return self.row_rects()[0][1]
        panel_width = self._stacked_panel_width()
        return QRectF(panel_width, 0.0, float(self.width()) - panel_width, float(self.height()))

    def roll_rect(self) -> QRectF:
        return self.lane_rect()

    def panel_state(self, seconds: float) -> FingeringStep | None:
        return panel_state(self.viewer, self.line, seconds)

    def seek_time_at(self, x: float, y: float) -> float | None:
        """The time of a point of the lane: by x, or by y in the falling roll; None outside the lane (the panels)."""
        lane = self.lane_rect()
        if not lane.contains(x, y):
            return None
        if self.notes_mode:
            return self.roll_lane.time_at_point(x, y, lane, self.clock.now(), self.window_seconds)
        return self.time_lane.time_at_x(x, lane, self.clock.now(), self.window_seconds)

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
        ratio = self.devicePixelRatioF()
        now = self.clock.now()
        layout = self.row_rects()
        for position, (row, (panel_rect, _lane)) in enumerate(zip(self.shown_rows(), layout, strict=False)):
            self._panels[position].paint(batch, renderer, panel_rect, self.viewer, row.line, row.context, ratio, now)
            if panel_rect.width() >= 1 and panel_rect.height() >= 1:
                targets, places = self._cues_of(position, row, panel_rect)
                paint_cues(batch, targets, places, now)
        self.lane.paint(batch, renderer, self.lane_rect(), now, self.window_seconds, ratio)

    def _cues_of(self, position: int, row: FingeringRow, panel_rect: QRectF) -> tuple[RingTargets,
                                                                                         dict[tuple, CueSpot]]:
        """The cue targets of a row and the spots of its diagram where its panel is drawn, redone only when the line,
        its context or the panel's place change."""
        rect = QRectF(round(panel_rect.left()), round(panel_rect.top()), round(panel_rect.width()),
                      round(panel_rect.height()))
        key = (row.context, rect.left(), rect.top(), rect.width(), rect.height())
        while len(self._row_cues) <= position:
            self._row_cues.append((FingeringLine(), (), RingTargets(), {}))
        line, cached_key, targets, places = self._row_cues[position]
        if line is not row.line:
            targets = fingering_cue_targets(self.viewer, row.line)
        if line is not row.line or cached_key != key:
            places = cue_places(row.context, rect)
            self._row_cues[position] = (row.line, key, targets, places)
        return targets, places


class FingeringCanvas(FingeringScene, ScrollingCanvas):
    """A fingering viewer in its QRhi widget: click on the lane to seek, wheel to zoom the lane."""

    def __init__(self, viewer: str, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        ScrollingCanvas.__init__(self, parent)
        self._init_fingering(viewer, clock)
        self.setMinimumHeight(220 if viewer in BUTTON_VIEWERS else 140)
        on_language_change(self, self.update)


class OffscreenFingering(FingeringScene, OffscreenSurface):
    """A fingering viewer offscreen (viewer engine, video export)."""

    def __init__(self, viewer: str) -> None:
        self._init_offscreen()
        self._init_fingering(viewer, self.offscreen_clock)


class FingeringOptions(QWidget):
    """Options of a fingering viewer in its bar: the instrument it reads with (if there is more than one), Written or
    Concert pitch (woodwinds and valves) and the harmonica key. A right click takes each one back to its default
    value: the instrument of the part (or the suggested one), Written and the suggested key."""

    option_chosen = Signal(str, str)

    def __init__(self, viewer: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self._suggested_key = KEY_NAMES[0]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        self.instrument_combo = FittedComboBox()
        explain(self.instrument_combo, lambda: translate("FingeringViewers", "Instrument"),
                lambda: translate("FingeringViewers", "The instrument this part is read on. Pick the one you play, "
                                                      "so the fingering fits it."))
        for instrument in viewer_instruments(viewer):
            self.instrument_combo.addItem(instrument.name, instrument.id)
        relabel_combo(self, self.instrument_combo, instrument_name)
        self.instrument_combo.activated.connect(
            lambda index: self.option_chosen.emit(OPTION_INSTRUMENT, self.instrument_combo.itemData(index)))
        enable_reset_on_right_click(self.instrument_combo, lambda: self.option_chosen.emit(OPTION_INSTRUMENT, ""),
                                    lambda: translate("FingeringViewers", "the instrument of the part"))
        layout.addWidget(self.instrument_combo)
        self.instrument_combo.setVisible(self.instrument_combo.count() > 1)
        self.pitch_mode: SegmentedControl | None = None
        if viewer in PITCH_MODE_VIEWERS:
            self.pitch_mode = SegmentedControl()
            self.pitch_mode.add_option(PITCH_WRITTEN, lambda: translate("FingeringViewers", "Written"),
                                       lambda: translate("FingeringViewers", "Show the note as written for this "
                                                                             "instrument"))
            self.pitch_mode.add_option(PITCH_CONCERT, lambda: translate("FingeringViewers", "Concert"),
                                       lambda: translate("FingeringViewers", "Show the note as it sounds"))
            self.pitch_mode.selected.connect(lambda mode: self.option_chosen.emit(OPTION_PITCH, mode))
            explain(self.pitch_mode, lambda: translate("FingeringViewers", "Written or Concert"),
                    lambda: translate("FingeringViewers", "Written shows the notes as the player of this instrument "
                                                          "reads them. Concert shows the notes as they sound."))
            enable_reset_on_right_click(self.pitch_mode, lambda: self.option_chosen.emit(OPTION_PITCH, ""),
                                        lambda: translate("FingeringViewers", "Written"))
            layout.addWidget(self.pitch_mode)
        self.system_control: SegmentedControl | None = None
        self.rows_control: SegmentedControl | None = None
        if viewer == BUTTON_ACCORDION_VIEWER:
            self.system_control = SegmentedControl()
            for system in button_accordion.SYSTEMS:
                self.system_control.add_option(
                    system, lambda system=system: translate("FingeringViewers", "System {system}").format(
                        system=system),
                    lambda system=system: translate("FingeringViewers", "Layout of the buttons: system {system}"
                                                    ).format(system=system))
            self.system_control.selected.connect(lambda system: self.option_chosen.emit(OPTION_SYSTEM, system))
            explain(self.system_control, lambda: translate("FingeringViewers", "System"),
                    lambda: translate("FingeringViewers", "How the buttons of your accordion are laid out. Pick the "
                                                          "system that matches your instrument."))
            enable_reset_on_right_click(self.system_control, lambda: self.option_chosen.emit(OPTION_SYSTEM, ""),
                                        lambda: translate("FingeringViewers", "the button system"))
            layout.addWidget(self.system_control)
            self.rows_control = SegmentedControl()
            for rows in button_accordion.ROW_COUNTS:
                self.rows_control.add_option(
                    str(rows), lambda rows=rows: translate("FingeringViewers", "%n rows", None, rows),
                    lambda rows=rows: translate("FingeringViewers", "Keyboard with %n rows of buttons", None, rows))
            self.rows_control.selected.connect(lambda rows: self.option_chosen.emit(OPTION_ROWS, rows))
            explain(self.rows_control, lambda: translate("FingeringViewers", "Rows"),
                    lambda: translate("FingeringViewers", "How many rows of buttons your keyboard has. Pick the "
                                                          "number that matches your instrument."))
            enable_reset_on_right_click(self.rows_control, lambda: self.option_chosen.emit(OPTION_ROWS, ""),
                                        lambda: translate("FingeringViewers", "the number of rows"))
            layout.addWidget(self.rows_control)
        self.harmonics_chip: ChipButton | None = None
        if viewer in HARMONICS_VIEWERS:
            self.harmonics_chip = ChipButton(lambda: translate("FingeringViewers", "Harmonics"), "ph.waves", "", True)
            explain(self.harmonics_chip, lambda: translate("FingeringViewers", "Harmonics"),
                    lambda: translate("FingeringViewers", "Writes the harmonic of each note beside its fingering in "
                                                          "Roll (h3 is the third). The same fingering gives several "
                                                          "notes: the harmonic tells how tight the lips go."))
            self.harmonics_chip.clicked.connect(
                lambda is_checked: self.option_chosen.emit(OPTION_HARMONICS, HARMONICS_ON if is_checked else ""))
            enable_reset_on_right_click(self.harmonics_chip, lambda: self.option_chosen.emit(OPTION_HARMONICS, ""),
                                        lambda: translate("FingeringViewers", "harmonics off"))
            layout.addWidget(set_zone(self.harmonics_chip, Zone.SHOW))
        self.key_combo: QComboBox | None = None
        if viewer == HARMONICA_VIEWER:
            self.key_combo = FittedComboBox()
            explain(self.key_combo, lambda: translate("FingeringViewers", "Key"),
                    lambda: translate("FingeringViewers", "The key of your harmonica. Leave it on automatic to use "
                                                          "the key that fits the song best."))
            self.key_combo.addItem("", "")
            for key_name in KEY_NAMES:
                self.key_combo.addItem(key_name, key_name)
            self.key_combo.activated.connect(
                lambda index: self.option_chosen.emit(OPTION_KEY, self.key_combo.itemData(index)))
            enable_reset_on_right_click(self.key_combo, lambda: self.option_chosen.emit(OPTION_KEY, ""),
                                        lambda: translate("FingeringViewers", "the suggested key"))
            layout.addWidget(self.key_combo)
            bind_call(self, self._apply_auto_key_text)
        # The time zoom of the lane, as in every viewer that moves with time (the wheel does the same).
        self.zoom = set_zone(ZoomOptions(), Zone.VIEW)
        layout.addWidget(self.zoom)

    def show_state(self, instrument_id: str, pitch_mode: str, key_choice: str, suggested_key: str,
                   system: str = "", row_count: int = 0, show_harmonics: bool = False) -> None:
        """Shows what is in use, without emitting: the instrument, the pitch mode, the key, the system and rows of
        the button accordion and the harmonics."""
        if self.harmonics_chip is not None:
            self.harmonics_chip.setChecked(show_harmonics)
        if self.system_control is not None:
            self.system_control.set_current(system)
            self.rows_control.set_current(str(row_count))
        index = self.instrument_combo.findData(instrument_id)
        if index >= 0:
            self.instrument_combo.setCurrentIndex(index)
        if self.pitch_mode is not None:
            self.pitch_mode.set_current(pitch_mode)
        if self.key_combo is not None:
            self._suggested_key = suggested_key
            self._apply_auto_key_text()
            self.key_combo.setCurrentIndex(max(0, self.key_combo.findData(key_choice)))

    def _apply_auto_key_text(self) -> None:
        self.key_combo.setItemText(0, translate("FingeringViewers", "Auto ({key})").format(key=self._suggested_key))


@dataclass(frozen=True)
class FingeringBuild:
    """What reading a part in a fingering viewer gives: the line, the panel context, the resolved instrument and the
    suggested harmonica key (empty on the others)."""

    line: FingeringLine
    context: PanelContext
    is_suggested_instrument: bool
    suggested_key: str
    is_auto_key: bool
    show_harmonics: bool = False
    is_timbre_heard: bool = False


def build_fingering(viewer: str, index: HandNoteIndex | None, part_instrument: str, options: dict[str, str],
                    transpose: int, color: QColor, audio_file: Path | None = None) -> FingeringBuild:
    """The line and the context of a fingering viewer with the notes of the part (`index`, a HandNoteIndex or None),
    its instrument and its options; `audio_file`, the track of the part, lets the saxophone suggestion hear its timbre.
    Used by the viewer on screen and by the video export (`video_frames`)."""
    if index is None:
        starts = ends = np.zeros(0)
        pitches = np.zeros(0, dtype=np.int32)
    else:
        starts, ends, pitches = index.starts, index.ends, index.pitches
    sounding = sounding_melody(starts, ends, pitches, transpose)
    resolved = resolve_instrument(viewer, part_instrument, options.get(OPTION_INSTRUMENT, ""), sounding,
                                  lambda: read_note_brightness(audio_file, *melody_notes(starts, ends, pitches)))
    instrument = resolved.instrument
    suggested_key = suggest_key(instrument, sounding) if viewer == HARMONICA_VIEWER else ""
    system = options.get(OPTION_SYSTEM, "")
    system = system if system in button_accordion.SYSTEMS else button_accordion.DEFAULT_SYSTEM
    row_count = int(options.get(OPTION_ROWS, "0") or 0)
    row_count = row_count if row_count in button_accordion.ROW_COUNTS else button_accordion.DEFAULT_ROW_COUNT
    key_name = options.get(OPTION_KEY, "") or suggested_key
    if key_name not in KEY_NAMES:
        key_name = suggested_key or KEY_NAMES[0]
    if viewer == WOODWIND_VIEWER:
        line = build_woodwind_line(starts, ends, pitches, instrument, transpose)
    elif viewer in (VALVES_VIEWER, SLIDE_VIEWER):
        line = build_brass_line(starts, ends, pitches, instrument, transpose)
    elif viewer == HARMONICA_VIEWER:
        line = build_harmonica_line(starts, ends, pitches, instrument, key_name, transpose)
    elif viewer == BUTTON_ACCORDION_VIEWER:
        line = build_button_accordion_line(starts, ends, pitches, instrument, system, row_count, transpose)
    elif viewer == PIANO_ACCORDION_VIEWER:
        hands = index.hands if index is not None else None
        line = build_piano_accordion_line(starts, ends, pitches, instrument, hands, transpose)
    else:
        line = build_bandoneon_line(starts, ends, pitches, instrument, transpose)
    if index is not None and len(index.glides):
        line = replace(line, glides=index.glides)
    pitch_mode = options.get(OPTION_PITCH, "")
    pitch_mode = pitch_mode if pitch_mode in PITCH_MODES else PITCH_WRITTEN
    is_buttons = viewer == BUTTON_ACCORDION_VIEWER
    context = PanelContext(viewer, instrument, pitch_mode, key_name, color.rgba(), system if is_buttons else "",
                           row_count if is_buttons else 0)
    is_auto_key = viewer == HARMONICA_VIEWER and not options.get(OPTION_KEY) and len(sounding) > 0
    return FingeringBuild(line, context, resolved.is_suggested, suggested_key, is_auto_key,
                          options.get(OPTION_HARMONICS) == HARMONICS_ON and viewer in HARMONICS_VIEWERS,
                          resolved.is_timbre_heard)


@dataclass(frozen=True)
class NoticeFacts:
    """What the bar of a viewer says, kept as data to build the text in the current language."""

    suggested_instrument: str = ""
    is_timbre_heard: bool = False
    suggested_key: str = ""
    octave_shift: int = 0
    uncovered: int = 0


class FingeringViewers(QObject):
    """The 5 fingering viewers of the stage: widgets, per work options and the line of each one."""

    options_changed = Signal()

    def __init__(self, clock: PlaybackClock, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.canvases = {viewer: FingeringCanvas(viewer, clock) for viewer in FINGERING_VIEWERS}
        self.option_widgets = {viewer: FingeringOptions(viewer) for viewer in FINGERING_VIEWERS}
        self._options: dict[str, dict[str, str]] = {}
        self._applied: dict[str, tuple] = {}
        self._notices: dict[str, NoticeFacts] = {}
        for viewer, widget in self.option_widgets.items():
            widget.option_chosen.connect(lambda name, value, viewer=viewer: self.set_option(viewer, name, value))
            widget.zoom.zoom_in_button.clicked.connect(lambda _=False, viewer=viewer: self.canvases[viewer].zoom(1))
            widget.zoom.zoom_out_button.clicked.connect(lambda _=False, viewer=viewer: self.canvases[viewer].zoom(-1))

    def options(self) -> dict[str, dict[str, str]]:
        """The chosen options (without the default ones) for view.json `stage.viewer_options`."""
        return {viewer: dict(values) for viewer, values in self._options.items() if values}

    def set_options(self, options: dict[str, dict[str, str]]) -> None:
        """The saved options of the work; those of a viewer that is not a fingering one are ignored."""
        self._options = {viewer: {name: value for name, value in values.items() if value and name != NOTES_OPTION}
                         for viewer, values in options.items() if viewer in FINGERING_VIEWERS}
        self._applied.clear()

    def option(self, viewer: str, name: str) -> str:
        return self._options.get(viewer, {}).get(name, "")

    def set_option(self, viewer: str, name: str, value: str) -> None:
        values = self._options.setdefault(viewer, {})
        if value:
            values[name] = value
        else:
            values.pop(name, None)
        self._applied.pop(viewer, None)
        self.options_changed.emit()

    def apply(self, viewer: str, index: HandNoteIndex | None, part_instrument: str, transpose: int, color: QColor,
              lines: tuple[tuple[str, HandNoteIndex | None], ...] = (), audio_file: Path | None = None) -> None:
        """Builds the line of the viewer with the notes of the part (`index`, a HandNoteIndex or None) and, if the
        part is a split section, one row per line (`lines`: name and notes of each, the highest first), read with the
        instrument and the key of the section; only if the notes, the instrument, the options, the transposition, the
        color or the track (`audio_file`, heard by the saxophone suggestion) changed."""
        options = self._options.get(viewer, {})
        # The key holds the indexes themselves, compared by identity: an id() could be reused by a new index.
        key = (index, part_instrument, transpose, tuple(sorted(options.items())), color.rgba(), lines, audio_file)
        if self._applied.get(viewer) == key:
            return
        self._applied[viewer] = key
        built = build_fingering(viewer, index, part_instrument, options, transpose, color, audio_file)
        context, line = built.context, built.line
        self.canvases[viewer].set_line(line, context, built.show_harmonics)
        rows = []
        for name, notes in lines:
            line_options = {**options, OPTION_INSTRUMENT: context.instrument.id, OPTION_KEY: context.key_name}
            line_built = build_fingering(viewer, notes, part_instrument, line_options, transpose, color)
            rows.append(FingeringRow(name, line_built.line, line_built.context))
        self.canvases[viewer].set_rows(tuple(rows))
        self.option_widgets[viewer].show_state(context.instrument.id, context.pitch_mode, options.get(OPTION_KEY, ""),
                                               built.suggested_key or KEY_NAMES[0], context.system,
                                               context.row_count, built.show_harmonics)
        self._notices[viewer] = NoticeFacts(instrument_name(context.instrument.id, context.instrument.name)
                                            if built.is_suggested_instrument else "", built.is_timbre_heard,
                                            context.key_name if built.is_auto_key else "", line.octave_shift,
                                            line.uncovered)

    def choose_accordion(self, name: str, value: str) -> None:
        """Chooses the system or the rows of the button accordion (command palette)."""
        self.set_option(BUTTON_ACCORDION_VIEWER, OPTION_SYSTEM if name == "system" else OPTION_ROWS, value)

    def accordion_choice(self, name: str) -> str:
        """The current system or rows of the button accordion (the default ones if none was chosen)."""
        if name == "system":
            return self.option(BUTTON_ACCORDION_VIEWER, OPTION_SYSTEM) or button_accordion.DEFAULT_SYSTEM
        return self.option(BUTTON_ACCORDION_VIEWER, OPTION_ROWS) or str(button_accordion.DEFAULT_ROW_COUNT)

    def line(self, viewer: str) -> FingeringLine:
        return self.canvases[viewer].line

    def context(self, viewer: str) -> PanelContext | None:
        return self.canvases[viewer].context

    def notice(self, viewer: str) -> str:
        """The notice of the bar: the suggestion (with "computed, may have errors"), the shifted octave and the notes
        without fingering."""
        facts = self._notices.get(viewer)
        if facts is None:
            return ""
        texts = []
        if facts.suggested_instrument and facts.is_timbre_heard:
            text = translate("FingeringViewers", "{instrument} suggested by timbre and register (calculated, may have "
                                                 "errors)")
            texts.append(text.format(instrument=facts.suggested_instrument))
        elif facts.suggested_instrument:
            texts.append(translate("FingeringViewers", "{instrument} suggested by register (calculated, may have "
                                                       "errors)").format(instrument=facts.suggested_instrument))
        if facts.suggested_key:
            texts.append(translate("FingeringViewers", "Harmonica in {key} suggested (calculated, may have "
                                                       "errors)").format(key=facts.suggested_key))
        if facts.octave_shift:
            texts.append(translate("FingeringViewers", "Octave shift {octaves:+d}: some notes do not fit this "
                                                       "instrument").format(octaves=facts.octave_shift))
        if facts.uncovered:
            texts.append(translate("FingeringViewers", "%n notes without a fingering", None, facts.uncovered))
        return "  ·  ".join(texts)

    def repaint(self, is_shown) -> None:
        """Repaints the viewers on the stage (`is_shown(viewer)`)."""
        for viewer, canvas in self.canvases.items():
            if is_shown(viewer):
                canvas.update()
