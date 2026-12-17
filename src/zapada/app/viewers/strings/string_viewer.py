"""String viewers: guitar, bass, ukulele and small plucked strings and bowed
strings. A single scene with 4 variants, because they share the fingerboard:

- On top, the legend: what sounds, what comes next and what is written inside each dot.
- The fingerboard (15 frets; on the bowed ones, fretless and with the guide tapes of the 1st position): what sounds now
  with its finger, its note or its degree in the chord, the other possible positions fainter and what comes
  next dotted.
- On the right, the panel: the current chord with its shape and the next one (guitar and ukulele), the big note with its
  string, fret and finger and its function in the chord (bass), or the note with its string, finger and position
  (bowed).
- At the bottom, a lane running with the fixed playhead, like the falling notes: the tablature (guitar, bass and, if
  chosen, the ukulele), the suggested strum (ukulele) or the notes with string and finger (bowed). What was already
  played stays dimmed.

In compact mode only the fingerboard remains. It is a GPU scene like the tablature: it builds a
`QuadBatch` per frame, is drawn in its QRhi widget and offscreen with the viewer engine.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.gpu import ImageSink, QuadBatch, TextAtlas, premultiplied
from zapada.app.ui.live_text import translate
from zapada.app.viewers.approach_cues import RING_STROKE, UPCOMING, CueSpot, RingTargets, paint_cues
from zapada.app.viewers.note_index import pitch_class_name, pitch_name
from zapada.app.viewers.part_split import FALLING_PART, MAIN_PART, PartSplitScene, PartSpot
from zapada.app.viewers.roll_lane import FALLING, RollLane, build_roll_lane_notes
from zapada.app.viewers.scrolling_scene import ScrollingCanvas, ScrollingScene
from zapada.app.viewers.strings.string_lanes import StringLaneScene
from zapada.app.viewers.strings.string_layout import (
    ALTERNATIVE_RING_RADIUS,
    BASS_KIND,
    BOARD_COLOR,
    BOWED_KIND,
    BOWED_POSITION_LABELS,
    BOWED_SEMITONES,
    CHORD_PANEL_HEIGHT,
    DASH_COS,
    DASH_SIN,
    DOT_INK,
    DOT_RADIUS,
    DOUBLE_INLAY_FRETS,
    FALLING_MAX_HEIGHT,
    FALLING_MIN_HEIGHT,
    FALLING_SHARE,
    FINGERS,
    FRET_COLOR,
    FRET_NUMBER_HEIGHT,
    FRETLESS_LINE_COLOR,
    GUITAR_KIND,
    INLAY_COLOR,
    INLAY_FRETS,
    INTERVALS,
    LANE_CAPTION_HEIGHT,
    LEGEND_HEIGHT,
    MARGIN,
    MAX_ALTERNATIVE_NOTES,
    MAX_STRING_GAP,
    MIN_BOARD_AREA,
    MIN_FULL_HEIGHT,
    MIN_LANE_HEIGHT,
    MIN_PANEL_WIDTH,
    MIN_VIBRATION_STRENGTH,
    NOTE_LANE,
    NOTE_PANEL_HEIGHT,
    NOTES,
    OPEN_CHIP_RADIUS,
    OPEN_COLUMN,
    OPEN_DOT_RADIUS,
    PANEL_GAP,
    PANEL_WIDTH,
    STRING_COLOR,
    STRUM_LANE,
    TABLATURE_LANE,
    UKULELE_KIND,
    UNKNOWN_VELOCITY,
    UPCOMING_NOTES,
    VIBRATION_FADE_SECONDS,
    VISIBLE_FRETS,
    AlternativePlace,
    Board,
    position_name,
)
from zapada.app.viewers.strings.string_panel import StringPanelScene
from zapada.app.viewers.strings.tablature import (
    DEFAULT_TAB_WINDOW_SECONDS,
    describe_finger,
    describe_fret,
    string_roll_labels,
)
from zapada.app.viewers.viewer_engine import OffscreenSurface, RollLaneScene
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.bowed import FINGER_SEMITONES, POSITION_SHIFT_SEMITONES
from zapada.instruments.string_notes import (
    HarmonyNotes,
    StringNotes,
    StrumStrokes,
    chord_at,
    interval_label,
    next_chord,
    read_chord_of,
)
from zapada.score.harmony import ChordReading, Key, chord_label
from zapada.transcription.glides import GlidePaths

LOADING_STATUS, FAILED_STATUS, NO_NOTES_STATUS = "loading", "failed", "no-notes"


class StringSceneError(ValueError):
    """The notes of the scene do not match its tuning."""


@dataclass(frozen=True)
class LitState:
    """What a string viewer lights at an instant: the board it shows, the notes that sound, the coming notes whose cue
    shows (they attack within the Upcoming window) and the alternative places of the sounding notes."""

    board: Board
    sounding: np.ndarray
    cued: list[int]
    alternatives: tuple[AlternativePlace, ...]


@dataclass
class StringScene:
    """What the work view gives the scene for a part (see `StringViewerScene.set_string_scene`)."""

    notes: StringNotes = field(default_factory=StringNotes)
    tuning: tuple[int, ...] = ()
    capo: int = 0
    neck_frets: int = VISIBLE_FRETS
    is_fretless: bool = False
    harmony: HarmonyNotes = field(default_factory=HarmonyNotes)
    strums: StrumStrokes = field(default_factory=StrumStrokes)
    glides: GlidePaths = field(default_factory=GlidePaths)


def string_thickness(string: int, count: int) -> float:
    """The drawn thickness of a string: the low ones (higher index from the top) are thicker, less steeply when there
    are many strings."""
    return 1.0 + (count - 1 - string) * (0.45 if count >= 6 else 0.7)


class StringViewerScene(ScrollingScene, RollLaneScene, PartSplitScene, StringPanelScene, StringLaneScene):
    """Scene of a string viewer. Not a widget: it uses width(), height(), devicePixelRatioF() and update() of its
    surface."""

    def _init_strings(self, clock: PlaybackClock, kind: str) -> None:
        self._init_scrolling(clock, DEFAULT_TAB_WINDOW_SECONDS)
        self.kind = kind
        self.scene = StringScene()
        self._highest_string = -1
        self.status = ""
        self.labels = FINGERS
        self._chord_key: Key | None = None
        self._panel_notes: StringNotes | None = None
        self._has_chords = False
        self._chord_style = "names"
        self._is_chord_simplified = False
        self.lane = STRUM_LANE if kind == UKULELE_KIND else NOTE_LANE if kind == BOWED_KIND else TABLATURE_LANE
        self.is_chord_shown = True
        self.is_lane_shown = True
        self.color = QColor(theme.ACCENT)
        self.roll_lane = RollLane(f"strings.{kind}")
        # The approach cue of each coming note on its spot of the neck.
        self._cue_targets = RingTargets()
        self.notes_mode = ""
        self._caption = self._atlas(12, QFont.Weight.Normal, "caption")
        self._title = self._atlas(11, QFont.Weight.DemiBold, "title")
        self._dot = self._atlas(13, QFont.Weight.Bold, "dot")
        self._medium = self._atlas(15, QFont.Weight.DemiBold, "medium")
        self._big = self._atlas(48, QFont.Weight.DemiBold, "big", theme.DISPLAY_FONT_FAMILY)
        self._arrows = self._atlas(26, QFont.Weight.Bold, "arrows")

    def _atlas(self, size: int, weight: QFont.Weight, name: str, family: str = theme.FONT_FAMILY) -> TextAtlas:
        # Off screen (video export) this can be the first font of the process: Inter is registered first, or the
        # atlas would draw with the system fallback.
        theme.load_bundled_fonts()
        font = QFont(family)
        font.setPixelSize(size)
        font.setWeight(weight)
        return TextAtlas(font, f"strings.{self.kind}.{name}")

    def _atlases(self) -> tuple[TextAtlas, ...]:
        return (self._caption, self._title, self._dot, self._medium, self._big, self._arrows)

    # What the work view sets.

    def set_chord_style(self, key: Key | None, style: str, is_simplified: bool) -> None:
        """How the chords of the viewer are written: names, degrees or both, and simplified to the triad."""
        self._chord_key, self._chord_style, self._is_chord_simplified = key, style, is_simplified
        self.update()

    def _chord_text(self, symbol: str) -> str:
        return chord_label(symbol, self._chord_key, self._chord_style, self._is_chord_simplified)

    def set_string_scene(self, scene: StringScene) -> None:
        self.scene = scene
        notes = scene.notes
        self._highest_string = int(notes.strings.max()) if len(notes) else -1
        self._refresh_cue_targets()
        self._refresh_roll()
        self.data_changed()

    def _refresh_roll(self) -> None:
        """The roll: the fret of each note inside its block (the finger on the bowed strings)."""
        notes = self.scene.notes
        labels, details = string_roll_labels(notes.strings, notes.fingers if self.is_bowed else notes.frets,
                                             len(self.scene.tuning))
        self.roll_lane.fingering_text = describe_finger if self.is_bowed else describe_fret
        self.roll_lane.set_notes(build_roll_lane_notes(notes.starts, notes.ends, notes.pitches,
                                                       np.zeros(len(notes), dtype=np.int32), (self.color,),
                                                       notes.velocities if len(notes.velocities) == len(notes)
                                                       else None, labels=labels, details=details,
                                                       glides=self.scene.glides.follow_notes(notes.starts, notes.ends,
                                                                                      notes.pitches)))

    def set_labels(self, labels: str) -> None:
        self.labels = labels
        self.update()

    def set_lane(self, lane: str) -> None:
        self.lane = lane
        self.update()

    def set_parts_shown(self, is_chord_shown: bool, is_lane_shown: bool) -> None:
        """The panel beside the neck and the lane under it (both off: only the neck)."""
        self.is_chord_shown, self.is_lane_shown = is_chord_shown, is_lane_shown
        self.update()

    def _refresh_cue_targets(self) -> None:
        notes = self.scene.notes
        self._cue_targets = RingTargets(notes.starts, tuple((index,) for index in range(len(notes))))

    def _cue_place(self, board: Board, place: tuple) -> CueSpot | None:
        """The spot of a coming note on the neck, while the neck shows it: the ring closes onto the note's own dot (the
        lit chip of an open string, the open ring or the dot of a fret) and is born at most half the string spacing
        wide, so it never covers the neighboring strings."""
        index = place[0]
        if not self.is_main_visible(board.first_fret, board.count, index):
            return None
        x, y = self._note_point(board, index)
        if self._is_on_chip(index):
            radius = float(OPEN_CHIP_RADIUS)
        elif int(self.scene.notes.fingers[index]) == 0:
            radius = OPEN_DOT_RADIUS + 1.0
        else:
            radius = float(DOT_RADIUS)
        return QPointF(x, y), radius, max(radius, board.string_spacing() / 2)

    def set_note_color(self, color: QColor) -> None:
        self.color = QColor(color)
        self._refresh_cue_targets()
        self._refresh_roll()
        self.update()

    def clear_color(self) -> QColor:
        return QColor(theme.SURFACE)

    @property
    def is_bowed(self) -> bool:
        return self.kind == BOWED_KIND

    # Geometry.

    def is_falling(self) -> bool:
        return self.notes_mode == FALLING

    def roll_height(self) -> float:
        """The height of the top roll in Falling (the notes fall toward the fingerboard); 0 in the other modes."""
        if not self.is_falling():
            return 0.0
        share = self.part_shares.get(FALLING_PART)
        if share is not None:
            room = max(FALLING_MIN_HEIGHT, self.height() - MIN_FULL_HEIGHT)
            return min(max(FALLING_MIN_HEIGHT, self.height() * share), room)
        return min(float(self.height()),
                   max(FALLING_MIN_HEIGHT, min(FALLING_MAX_HEIGHT, self.height() * FALLING_SHARE)))

    def layout_height(self) -> float:
        """The height shared by the fingerboard, the panel and the lane: that of the viewer minus the top roll."""
        return float(self.height()) - self.roll_height()

    def shows_compact(self) -> bool:
        """Only the neck: the person turned off the panel and the lane, or the viewer is too short for them."""
        return (not self.is_chord_shown and not self.is_lane_shown) or self.layout_height() < MIN_FULL_HEIGHT

    def panel_width(self) -> float:
        if (self.shows_compact() or not self.is_chord_shown or self.width() < MIN_PANEL_WIDTH
                or not self.has_panel_content()):
            return 0.0
        return PANEL_WIDTH

    def has_panel_content(self) -> bool:
        """Whether the panel can ever show something. The chord panel of a guitar or ukulele part that has no chord
        (and no suggested strum) would stay empty all along, so the fingerboard takes its width instead."""
        notes = self.scene.notes
        if self.kind not in (GUITAR_KIND, UKULELE_KIND) or len(self.scene.strums):
            return True
        if self._panel_notes is not notes:
            self._panel_notes = notes
            self._has_chords = any(read_chord_of(notes.event_pitches(event)) is not None
                                   for event in range(len(notes.event_starts)))
        return self._has_chords

    def lane_rect(self) -> QRectF | None:
        """The bottom lane (without its title), or None in compact and in Falling (the roll goes on top)."""
        if self.shows_compact() or not self.is_lane_shown or self.is_falling():
            return None
        board_height = max(1, len(self.scene.tuning)) * MAX_STRING_GAP + FRET_NUMBER_HEIGHT
        panel_height = 0
        if self.panel_width():
            panel_height = CHORD_PANEL_HEIGHT if self.kind in (GUITAR_KIND, UKULELE_KIND) else NOTE_PANEL_HEIGHT
        # The default never leaves the fingerboard less than a drag can (MIN_BOARD_AREA), so the boundary starts
        # inside its own limits.
        above = LEGEND_HEIGHT + 6 + max(board_height, panel_height, MIN_BOARD_AREA) + LANE_CAPTION_HEIGHT
        height = max(MIN_LANE_HEIGHT, self.height() - above)
        share = self.part_shares.get(MAIN_PART)
        if share is not None:
            room = self.height() - LEGEND_HEIGHT - 6 - MIN_BOARD_AREA - LANE_CAPTION_HEIGHT
            height = min(max(MIN_LANE_HEIGHT, self.height() * share), max(MIN_LANE_HEIGHT, room))
        return QRectF(0.0, self.height() - height, float(self.width()), height)

    def part_spot(self) -> PartSpot | None:
        """The boundary of the lane (the line over its title) or, in Falling, of the roll on top."""
        height = float(self.height())
        if self.is_falling():
            if self.shows_compact() or height - MIN_FULL_HEIGHT < FALLING_MIN_HEIGHT:
                return None
            return PartSpot(FALLING_PART, Qt.Orientation.Vertical, self.roll_height(), FALLING_MIN_HEIGHT,
                            height - MIN_FULL_HEIGHT, lambda position: position / height)
        lane = self.lane_rect()
        if lane is None:
            return None
        lowest = LEGEND_HEIGHT + 6 + MIN_BOARD_AREA
        highest = height - MIN_LANE_HEIGHT - LANE_CAPTION_HEIGHT
        return PartSpot(MAIN_PART, Qt.Orientation.Vertical, lane.top() - LANE_CAPTION_HEIGHT, lowest,
                        max(lowest, highest), lambda position: (height - position - LANE_CAPTION_HEIGHT) / height)

    def board(self, first_fret: int, count: int | None = None) -> Board:
        lane = self.lane_rect()
        bottom_limit = (lane.top() - LANE_CAPTION_HEIGHT if lane is not None
                        else self.layout_height()) - FRET_NUMBER_HEIGHT
        top = float(LEGEND_HEIGHT + 6)
        strings = max(1, len(self.scene.tuning))
        height = max(24.0, min(bottom_limit - top, strings * MAX_STRING_GAP))
        left = float(MARGIN)
        right = self.width() - self.panel_width() - (PANEL_GAP if self.panel_width() else MARGIN)
        nut = left + OPEN_COLUMN
        count = count or self.visible_frets()
        padding = height / (strings * 2)
        gap = (height - 2 * padding) / max(1, strings - 1)
        # String 0 (the lowest on the instrument) goes at the bottom, as the player sees the neck.
        ys = tuple(top + padding + (strings - 1 - string) * gap for string in range(strings))
        return Board(left, top, max(nut + 40.0, right), top + height, nut, first_fret, count, ys)

    def visible_frets(self) -> int:
        if self.is_bowed:
            return BOWED_SEMITONES
        return max(1, min(VISIBLE_FRETS, self.scene.neck_frets))

    def fret_window(self, frets: list[int], has_open: bool, keeps_all: bool = False) -> tuple[int, int]:
        """From which fret and how many frets the neck shows. From the nut (fret 0), with the usual frets, unless
        what sounds and what comes next asks for higher frets: with an open string among them the neck stretches to
        the last fret needed (the nut and the open strings are not lost); without open strings, the window moves up.
        With `keeps_all`, a span wider than the usual frets stretches the neck instead, so that every fret asked is
        drawn at its own place."""
        count = self.visible_frets()
        if self.is_bowed or not frets:
            return 0, count
        highest = max(frets)
        if highest <= count:
            return 0, count
        if has_open and highest < self.scene.neck_frets:
            return 0, highest + 1
        first = min(max(0, self.scene.neck_frets - count), highest - count + 2)
        lowest = min((fret for fret in frets if fret > 0), default=highest)
        if keeps_all and lowest <= first:
            first = max(0, lowest - 1)
            return first, max(count, min(highest, self.scene.neck_frets) - first)
        return first, count

    def roll_rect(self) -> QRectF | None:
        """Where the roll is (on top in Falling, in the place of the lane in Scroll), or None if there is no roll."""
        if self.is_falling():
            return QRectF(0.0, 0.0, float(self.width()), self.roll_height())
        return self.lane_rect() if self.notes_mode else None

    def seek_time_at(self, x: float, y: float) -> float | None:
        """The time a click at (x, y) seeks to: that of the lane or the roll; None if the click falls on neither."""
        roll = self.roll_rect()
        if roll is not None:
            if not roll.contains(x, y):
                return None
            return self.roll_lane.time_at_point(x, y, roll, self.clock.now(), self.window_seconds)
        lane = self.lane_rect()
        return self.time_at_x(x) if lane is not None and y >= lane.top() else None

    # Drawing.

    def describe_state(self) -> str:
        return (f"viewer {self.kind}, tuning {self.scene.tuning}, {len(self.scene.notes)} notes, "
                f"highest string {self._highest_string}")

    def _check_scene(self) -> None:
        """The notes must fall on the strings of the scene's tuning; otherwise it is a data error."""
        if self._highest_string >= len(self.scene.tuning):
            raise StringSceneError(f"the notes use string {self._highest_string} and the tuning has "
                                   f"{len(self.scene.tuning)} strings")

    def set_status(self, status: str) -> None:
        """Why the viewer has no notes to show: being read (`LOADING_STATUS`), they could not be read
        (`FAILED_STATUS`) or the part has none (`NO_NOTES_STATUS`); empty draws the fingerboard."""
        if status != self.status:
            self.status = status
            self.update()

    def _status_lines(self) -> tuple[tuple[str, str], ...]:
        """The lines of the empty state: the first in the title, the next (what to do) fainter."""
        if self.status == LOADING_STATUS:
            return ((translate("WorkView", "Loading notes..."), "title"),)
        if self.status == FAILED_STATUS:
            return ((translate("WorkView", "Could not load the notes."), "title"),)
        instrument = {GUITAR_KIND: translate("StringViewer", "guitar"), BASS_KIND: translate("StringViewer", "bass"),
                      UKULELE_KIND: translate("StringViewer", "ukulele"),
                      BOWED_KIND: translate("StringViewer", "violin")}[self.kind]
        return ((translate("StringViewer", "This part has no {instrument} notes.").format(instrument=instrument),
                 "title"),
                (translate("StringViewer", "Choose the {instrument} part or transcribe it from the Part menu.").format(
                    instrument=instrument), "caption"))

    def _paint_empty(self, batch: QuadBatch, renderer: ImageSink) -> None:
        """The empty state, centered: says what is missing and what to do, instead of an empty canvas or an error per
        frame."""
        ratio = self.devicePixelRatioF()
        top = self.height() / 2 - 20
        for text, style in self._status_lines():
            atlas, color = (self._title, theme.TEXT_MUTED) if style == "title" else (self._caption, theme.TEXT_FAINT)
            width = atlas.entry(text, color, ratio).logical_width
            atlas.add_text(batch, text, max(8.0, (self.width() - width) / 2), top, color, ratio)
            top += 24
        for atlas in self._atlases():
            atlas.register(renderer)

    def paint_scene(self, batch: QuadBatch, renderer: ImageSink) -> None:
        if self.status or not self.scene.tuning:
            self._paint_empty(batch, renderer)
            return
        if not self.is_falling():
            self._paint_instrument(batch, renderer)
            return
        roll = self.roll_height()
        instrument = QuadBatch()
        self._paint_instrument(instrument, renderer)
        instrument.translate(0.0, roll)
        self.roll_lane.paint(batch, renderer, QRectF(0.0, 0.0, float(self.width()), roll), self.clock.now(),
                             self.window_seconds, self.devicePixelRatioF())
        batch.extend(instrument)

    def _paint_instrument(self, batch: QuadBatch, renderer: ImageSink) -> None:
        self._check_scene()
        ratio = self.devicePixelRatioF()
        now = self.clock.now()
        state = self.lit_state(now)
        board, sounding = state.board, state.sounding
        chord = self._context_chord(now, sounding)
        self._paint_board(batch, board, ratio, now, sounding, chord)
        self._paint_alternatives(batch, board, state.alternatives)
        for index in sounding:
            self._paint_dot(batch, board, int(index), chord, ratio, self.glide_bend(int(index), now))
        # A coming note has no mark of its own on the neck: only its closing ring, within the Upcoming window.
        paint_cues(batch, self._cue_targets, lambda place: self._cue_place(board, place), now)
        self._paint_legend(batch, board, now, chord, ratio)
        if self.panel_width():
            self._paint_panel(batch, board, now, sounding, chord, ratio)
        lane = self.lane_rect()
        if lane is not None and self.notes_mode:
            self._paint_roll_lane(batch, renderer, lane, now, ratio)
        elif lane is not None:
            self._paint_lane(batch, lane, now, ratio)
        for atlas in self._atlases():
            atlas.register(renderer)

    def lit_state(self, now: float) -> LitState:
        """What is lit at `now`: the board window, the notes that sound, the coming notes with a cue and the
        alternative places. The alternatives come from the sounding notes of this very state, never from another
        query, so they appear and disappear with their main note."""
        notes = self.scene.notes
        sounding = notes.sounding(now) if len(notes) else np.zeros(0, dtype=np.int64)
        cued = self._cued(now)
        board = self.board(*self._lit_window(sounding, cued))
        cued = [index for index in cued if self.is_main_visible(board.first_fret, board.count, index)]
        return LitState(board, sounding, cued, self.alternative_places(board, sounding))

    def _lit_window(self, sounding: np.ndarray, cued: list[int]) -> tuple[int, int]:
        """The fret window of what is lit: it also shows the notes whose cue is closing, unless that would push a
        sounding note out of the neck: what sounds always has priority over what comes next."""
        notes = self.scene.notes

        def window(indexes, keeps_all: bool) -> tuple[int, int]:
            return self.fret_window([int(notes.frets[index]) for index in indexes],
                                    any(int(notes.fingers[index]) == 0 for index in indexes), keeps_all)

        first, count = window([*sounding, *cued], False)
        if all(self.is_main_visible(first, count, int(index)) for index in sounding):
            return first, count
        return window(sounding, True)

    def is_main_visible(self, first_fret: int, count: int, index: int) -> bool:
        """Whether the place of a note is on the neck of a window: its open chip, or a fret inside it."""
        notes = self.scene.notes
        fret = int(notes.frets[index])
        if self.is_bowed or int(notes.fingers[index]) == 0:
            return True
        return first_fret < fret <= first_fret + count

    def alternative_places(self, board: Board, sounding: np.ndarray) -> tuple[AlternativePlace, ...]:
        """The other strings and frets that give the same note, for each sounding note, while 1 or 2 notes sound."""
        if self.is_bowed or not 0 < len(sounding) <= MAX_ALTERNATIVE_NOTES:
            return ()
        notes = self.scene.notes
        last = board.first_fret + board.count
        places = []
        for index in sounding:
            if not self.is_main_visible(board.first_fret, board.count, int(index)):
                continue
            midi, chosen = int(notes.pitches[index]), int(notes.strings[index])
            for string, open_midi in enumerate(self.scene.tuning):
                fret = midi - open_midi
                if string == chosen or fret <= board.first_fret or fret < max(1, self.scene.capo) \
                        or fret > min(last, self.scene.neck_frets):
                    continue
                places.append(AlternativePlace(int(index), string, fret))
        return tuple(places)

    def _cued(self, now: float) -> list[int]:
        """The coming notes whose cue shows at `now`: those attacking within the Upcoming window (none with No cue)."""
        notes = self.scene.notes
        if not len(notes) or not UPCOMING.is_shown:
            return []
        first = int(np.searchsorted(notes.starts, now, side="right"))
        last = int(np.searchsorted(notes.starts, now + UPCOMING.seconds, side="right"))
        return list(range(first, last))

    def next_note_names(self, now: float) -> list[str]:
        """The names of the next 3 attacks (from the bass, its lowest note; from the bowed ones, the note of the line,
        which goes before its double stop), for the legend and the panel; none with No cue."""
        notes = self.scene.notes
        if not len(notes) or not UPCOMING.is_shown:
            return []
        return [self._next_note_name(notes.event_notes(event)[0])
                for event in notes.upcoming_events(now, UPCOMING_NOTES)]

    def _context_chord(self, now: float, sounding: np.ndarray) -> ChordReading | None:
        """The chord the degrees are read with: that of the part (guitar, ukulele) or, on the bass, that of the
        harmony of the work with the bass note; without harmony, that of the part."""
        notes = self.scene.notes
        if not len(notes):
            return None
        if self.kind == BASS_KIND and len(self.scene.harmony):
            pitches = set(self.scene.harmony.sounding_pitches(now))
            if pitches:
                pitches.update(int(notes.pitches[index]) for index in sounding)
                reading = read_chord_of(tuple(sorted(pitches)))
                if reading is not None:
                    return reading
        return chord_at(notes, now)

    def _label(self, index: int, chord: ChordReading | None) -> str:
        notes = self.scene.notes
        midi = int(notes.pitches[index])
        if self.labels == NOTES:
            return pitch_class_name(midi)
        if self.labels == INTERVALS:
            return interval_label(midi, chord)
        finger = int(notes.fingers[index])
        return str(finger) if finger else ""

    def _paint_board(self, batch: QuadBatch, board: Board, ratio: float, now: float, sounding: np.ndarray,
                     chord: ChordReading | None) -> None:
        height = board.bottom - board.top
        end = board.fret_line_x(board.first_fret + board.count)
        batch.add_rect(board.nut, board.top, end - board.nut + 6, height, BOARD_COLOR, 4.0)
        if self.is_bowed:
            self._paint_bowed_guides(batch, board, ratio, now, sounding)
        else:
            self._paint_frets(batch, board, ratio, end)
        if board.first_fret == 0:
            batch.add_rect(board.nut - 5, board.top - 2, 7, height + 4, theme.KEY_WHITE_SHADE, 2.0)
        notes = self.scene.notes
        lit = {int(notes.strings[index]): index for index in sounding if int(notes.fingers[index]) == 0}
        strings = len(board.string_ys)
        for string, y in enumerate(board.string_ys):
            thickness = string_thickness(string, strings)
            batch.add_rect(board.nut - OPEN_COLUMN, y - thickness / 2, end + 6 - board.nut + OPEN_COLUMN, thickness,
                           STRING_COLOR)
            self._paint_open_chip(batch, board, string, y, lit.get(string), chord, ratio)
        for index in sounding:
            self._paint_vibration(batch, board, int(index), now, end + 6,
                                  string_thickness(int(notes.strings[index]), strings))

    def glide_bend(self, index: int, now: float) -> float:
        """How many semitones a glide under way moves the finger of a sounding note (0 without a glide)."""
        notes = self.scene.notes
        return self.scene.glides.bend_at(now, float(notes.starts[index]), float(notes.ends[index]),
                                         int(notes.pitches[index]))

    def bent_x(self, board: Board, fret: float) -> float:
        """Where the finger is on a fret with decimals, while it slides along the string in a glide: on the wire of
        a bowed string, between the wires of a fretted one; never before the nut."""
        fret = max(0.0, fret)
        if self.is_bowed:
            return board.fret_line_x(fret)
        middle = (board.fret_line_x(max(0.0, fret - 1)) + board.fret_line_x(fret)) / 2
        return board.nut + (middle - board.nut) * fret if fret < 1 else middle

    def vibration_start(self, board: Board, index: int, bend: float = 0.0) -> float:
        """The x where the vibrating span of a note starts: the nut if open, the pressed fret (its wire; the finger
        on the bowed ones) or the capo; if the fret is before what is visible, the nut. In a glide, the finger as it
        slides (`bend` semitones from the note)."""
        notes = self.scene.notes
        fret = int(notes.frets[index])
        if bend:
            return max(board.nut, self.bent_x(board, fret + bend))
        capo = self.scene.capo
        if self.is_bowed:
            return board.nut if fret <= 0 else board.fret_line_x(fret)
        if fret <= 0 or (capo and fret == capo and int(notes.fingers[index]) == 0):
            return board.fret_line_x(capo) if capo > board.first_fret else board.nut
        return max(board.nut, board.fret_line_x(fret))

    def vibration_strength(self, index: int, now: float) -> float:
        """0 to 1: the velocity of the note times the decay at the end (soft, during the last seconds it sounds)."""
        notes = self.scene.notes
        velocity = int(notes.velocities[index]) if len(notes.velocities) else 0
        loudness = min(velocity if velocity > 0 else UNKNOWN_VELOCITY, 127) / 127
        remaining = min(1.0, max(0.0, float(notes.ends[index]) - now) / VIBRATION_FADE_SECONDS)
        fade = remaining * remaining * (3 - 2 * remaining)
        return (MIN_VIBRATION_STRENGTH + (1 - MIN_VIBRATION_STRENGTH) * loudness) * fade

    def _paint_vibration(self, batch: QuadBatch, board: Board, index: int, now: float, bridge: float,
                         thickness: float) -> None:
        """Paints the sounding string from the finger (or the nut) to the visible edge of the neck, in the color of
        the note."""
        strength = self.vibration_strength(index, now)
        if strength <= 0.0:
            return
        start = self.vibration_start(board, index, self.glide_bend(index, now))
        y = board.string_ys[int(self.scene.notes.strings[index])]
        color = QColor(self.color)
        color.setAlpha(round(255 * strength))
        glow = QColor(self.color)
        glow.setAlpha(round(60 * strength))
        batch.add_rect(start, y - thickness - 2, bridge - start, 2 * thickness + 4, glow, thickness + 2)
        batch.add_rect(start, y - thickness / 2 - 0.5, bridge - start, thickness + 1.0, color)

    def _paint_open_chip(self, batch: QuadBatch, board: Board, string: int, y: float, sounding_index: int | None,
                         chord: ChordReading | None, ratio: float) -> None:
        """The open string left of the nut: its name in a chip. When the open string sounds, the chip fills and the
        string lights up to the nut."""
        x = board.note_x(0, self.is_bowed)
        name = pitch_class_name(self.scene.tuning[string])
        if sounding_index is None:
            batch.add_rect(x - OPEN_CHIP_RADIUS, y - OPEN_CHIP_RADIUS, 2 * OPEN_CHIP_RADIUS, 2 * OPEN_CHIP_RADIUS,
                           theme.BORDER_STRONG, OPEN_CHIP_RADIUS)
            batch.add_rect(x - OPEN_CHIP_RADIUS + 1.5, y - OPEN_CHIP_RADIUS + 1.5, 2 * OPEN_CHIP_RADIUS - 3,
                           2 * OPEN_CHIP_RADIUS - 3, theme.SURFACE, OPEN_CHIP_RADIUS - 1.5)
            self._centered(self._title, batch, name, x, y + 4, theme.TEXT_MUTED, ratio)
            return
        glow = QColor(self.color)
        glow.setAlpha(70)
        batch.add_rect(x, y - 1.5, board.nut - x, 3.0, self.color)
        batch.add_rect(x - OPEN_CHIP_RADIUS - 2, y - OPEN_CHIP_RADIUS - 2, 2 * OPEN_CHIP_RADIUS + 4,
                       2 * OPEN_CHIP_RADIUS + 4, glow, OPEN_CHIP_RADIUS + 2)
        batch.add_rect(x - OPEN_CHIP_RADIUS, y - OPEN_CHIP_RADIUS, 2 * OPEN_CHIP_RADIUS, 2 * OPEN_CHIP_RADIUS,
                       self.color, OPEN_CHIP_RADIUS)
        self._centered(self._title, batch, self._label(sounding_index, chord) or name, x, y + 4, DOT_INK, ratio)

    def _paint_frets(self, batch: QuadBatch, board: Board, ratio: float, end: float) -> None:
        middle = (board.top + board.bottom) / 2
        height = board.bottom - board.top
        last = board.first_fret + board.count
        inlays, lines = [], []
        for fret in range(board.first_fret + 1, last + 1):
            x = board.fret_line_x(fret)
            center = (board.fret_line_x(fret - 1) + x) / 2
            if fret in INLAY_FRETS:
                inlays.append((center - 6, middle - 6, 12, 12))
            elif fret in DOUBLE_INLAY_FRETS:
                inlays += [(center - 6, board.top + height * share - 6, 12, 12) for share in (0.27, 0.73)]
            lines.append((x - 1.25, board.top, 2.5, height))
        if inlays:
            batch.add_shapes(np.array(inlays), premultiplied(INLAY_COLOR), radius=6.0)
        color = FRETLESS_LINE_COLOR if self.scene.is_fretless else FRET_COLOR
        batch.add_shapes(np.array(lines), premultiplied(color))
        for fret in range(board.first_fret + 1, last + 1):
            center = (board.fret_line_x(fret - 1) + board.fret_line_x(fret)) / 2
            self._centered(self._title, batch, str(fret), center, board.bottom + 17,
                           theme.TEXT_MUTED if fret in INLAY_FRETS + DOUBLE_INLAY_FRETS else theme.TEXT_FAINT, ratio)
        capo = self.scene.capo
        if capo and board.first_fret < capo <= last:
            x = board.fret_line_x(capo) - 7
            batch.add_rect(x - 4, board.top - 4, 8, height + 8, theme.TEXT_MUTED, 3.0)

    def _paint_bowed_guides(self, batch: QuadBatch, board: Board, ratio: float, now: float,
                            sounding: np.ndarray) -> None:
        """Fretless: the guide tapes of the 1st position (dotted lines with their finger) and the band of the hand
        position of what sounds. The texts go in the bottom row of the neck, where no dot covers them: the name of
        the band replaces the fingers of the 1st position and the fixed positions falling in it."""
        notes = self.scene.notes
        baseline = board.bottom + 17
        positions = [int(notes.hand_positions[index]) for index in sounding if notes.hand_positions[index]]
        band_span = None
        if positions:
            position = positions[0]
            first = FINGER_SEMITONES[1] + POSITION_SHIFT_SEMITONES * (position - 1)
            last = FINGER_SEMITONES[4] + POSITION_SHIFT_SEMITONES * (position - 1)
            left = board.fret_line_x(first - 1) if first > 1 else board.nut
            right = (board.fret_line_x(last) + board.fret_line_x(last + 1)) / 2
            band = QColor(self.color)
            band.setAlpha(22)
            batch.add_rect(left, board.top - 4, right - left, board.bottom - board.top + 8, band)
            name = position_name(position)
            width = self._title.entry(name, self.color, ratio).logical_width
            self._title.add_text(batch, name, left + 6, baseline, self.color, ratio)
            band_span = (left, max(right, left + 6 + width))
        dash_ys = np.arange(board.top + 2, board.bottom, 7.0)
        for finger, semitones in FINGER_SEMITONES.items():
            x = board.fret_line_x(semitones)
            dashes = np.column_stack([np.full(len(dash_ys), x - 0.75), dash_ys, np.full(len(dash_ys), 1.5),
                                      np.full(len(dash_ys), 2.5)])
            batch.add_shapes(dashes, premultiplied(theme.BORDER_STRONG))
            if band_span is None or positions[0] == 1:
                self._centered(self._title, batch, str(finger), x, baseline, theme.TEXT_FAINT, ratio)
        for position in BOWED_POSITION_LABELS:
            x = board.fret_line_x(FINGER_SEMITONES[1] + POSITION_SHIFT_SEMITONES * (position - 1))
            name = position_name(position)
            half = self._title.entry(name, theme.TEXT_FAINT, ratio).logical_width / 2
            if band_span is not None and x + half > band_span[0] - 8 and x - half < band_span[1] + 8:
                continue
            self._centered(self._title, batch, name, x, baseline, theme.TEXT_FAINT, ratio)

    def _note_point(self, board: Board, index: int) -> tuple[float, float]:
        notes = self.scene.notes
        fret = int(notes.frets[index])
        is_open = fret == 0 or (not self.is_bowed and fret == self.scene.capo and self.scene.capo > 0)
        x = board.note_x(0 if is_open and not self.scene.capo else fret, self.is_bowed)
        if is_open and self.scene.capo:
            x = board.fret_line_x(self.scene.capo) - 7
        return x, board.string_ys[int(notes.strings[index])]

    def _is_on_chip(self, index: int) -> bool:
        """An open string lights in its chip left of the nut (with a capo, on the capo)."""
        return int(self.scene.notes.fingers[index]) == 0 and (self.is_bowed or not self.scene.capo)

    def _paint_dot(self, batch: QuadBatch, board: Board, index: int, chord: ChordReading | None, ratio: float,
                   bend: float = 0.0) -> None:
        """The finger of a sounding note; in a glide it slides along the string, `bend` semitones from the note."""
        x, y = self._note_point(board, index)
        if bend:
            x = self.bent_x(board, int(self.scene.notes.frets[index]) + bend)
        label = self._label(index, chord)
        if int(self.scene.notes.fingers[index]) == 0 and not bend:
            if self._is_on_chip(index):
                return
            batch.add_rect(x - OPEN_DOT_RADIUS - 1, y - OPEN_DOT_RADIUS - 1, 2 * OPEN_DOT_RADIUS + 2,
                           2 * OPEN_DOT_RADIUS + 2, self.color, OPEN_DOT_RADIUS + 1)
            batch.add_rect(x - OPEN_DOT_RADIUS + 1.5, y - OPEN_DOT_RADIUS + 1.5, 2 * OPEN_DOT_RADIUS - 3,
                           2 * OPEN_DOT_RADIUS - 3, theme.BACKGROUND, OPEN_DOT_RADIUS - 1.5)
            if label:
                self._centered(self._title, batch, label, x, y + 4, self.color, ratio)
            return
        batch.add_rect(x - DOT_RADIUS, y - DOT_RADIUS, 2 * DOT_RADIUS, 2 * DOT_RADIUS, self.color, DOT_RADIUS)
        if label:
            self._centered(self._dot, batch, label, x, y + 4.5, DOT_INK, ratio)

    @staticmethod
    def _add_cue_swatch(batch: QuadBatch, x: float, y: float, radius: float) -> None:
        """The legend's swatch of what comes next: the Upcoming ring itself, a thin outline in the accent color."""
        batch.add_rings(np.array([[x - radius, y - radius, 2 * radius, 2 * radius]]),
                        premultiplied(theme.ACCENT), RING_STROKE, radius)

    def _paint_alternatives(self, batch: QuadBatch, board: Board, places: tuple[AlternativePlace, ...]) -> None:
        """The alternative places of the sounding notes: a dashed ring in the color of the note."""
        color = QColor(self.color)
        color.setAlpha(200)
        for place in places:
            x, y = board.note_x(place.fret, False), board.string_ys[place.string]
            beads = np.column_stack([x + ALTERNATIVE_RING_RADIUS * DASH_COS - 1.25,
                                     y + ALTERNATIVE_RING_RADIUS * DASH_SIN - 1.25,
                                     np.full(len(DASH_COS), 2.5), np.full(len(DASH_COS), 2.5)])
            batch.add_shapes(beads, premultiplied(color), radius=1.25)

    def _paint_legend(self, batch: QuadBatch, board: Board, now: float, chord: ChordReading | None,
                      ratio: float) -> None:
        baseline = LEGEND_HEIGHT - 8
        x = board.nut
        batch.add_rect(x, baseline - 9, 10, 10, self.color, 5.0)
        sounding_text = translate("StringViewer", "Sounding now")
        x += 16 + self._caption.add_text(batch, sounding_text, x + 16, baseline, theme.TEXT_MUTED, ratio)
        following = self._following_text(now, chord)
        if following:
            self._add_cue_swatch(batch, x + 19, baseline - 4, 5.5)
            self._caption.add_text(batch, following, x + 30, baseline, theme.TEXT_MUTED, ratio)
        hint = {FINGERS: translate("StringViewer", "Number: left-hand finger"),
                NOTES: translate("StringViewer", "Letter: note name"),
                INTERVALS: translate("StringViewer", "Degree in the chord")}[self.labels]
        width = self._caption.entry(hint, theme.TEXT_FAINT, ratio).logical_width
        right = board.fret_line_x(board.first_fret + board.count)
        if right - width > x + 220:
            self._caption.add_text(batch, hint, right - width, baseline, theme.TEXT_FAINT, ratio)

    def _following_text(self, now: float, chord: ChordReading | None) -> str:
        """What comes next, in words (nothing with No cue: the part is played from memory or by ear)."""
        notes = self.scene.notes
        if not len(notes):
            return translate("StringViewer", "No notes to show")
        if not UPCOMING.is_shown:
            return ""
        if self.kind in (GUITAR_KIND, UKULELE_KIND):
            following = next_chord(notes, now, chord)
            if following is not None:
                seconds = max(0.0, float(notes.event_starts[following[0]]) - now)
                return translate("StringViewer",
                                 "Next {chord}, in {seconds} s").format(chord=self._chord_text(following[1].symbol),
                                                                 seconds=f"{seconds:.1f}")
        names = self.next_note_names(now)
        if not names:
            return ""
        return translate("StringViewer", "Next {notes}").format(notes=", ".join(names))

    def _next_note_name(self, index: int) -> str:
        notes = self.scene.notes
        name = pitch_name(int(notes.pitches[index]))
        if self.is_bowed and int(notes.fingers[index]) == 0:
            return translate("StringViewer", "{note} open").format(note=name)
        return name

    # Right panel.


    # Bottom lane.


class StringViewerWidget(StringViewerScene, ScrollingCanvas):
    """A strings viewer in its QRhi widget: click on the lane to seek, wheel to zoom the time."""

    def __init__(self, clock: PlaybackClock, kind: str, parent: QWidget | None = None) -> None:
        ScrollingCanvas.__init__(self, parent)
        self._init_strings(clock, kind)
        self.setMinimumHeight(140)

    def sizeHint(self) -> QSize:
        return QSize(1100, 420)


class OffscreenStringViewer(StringViewerScene, OffscreenSurface):
    """A string viewer offscreen (viewer engine)."""

    def __init__(self, kind: str) -> None:
        self._init_offscreen()
        self._init_strings(self.offscreen_clock, kind)
