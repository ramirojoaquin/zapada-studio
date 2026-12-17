"""The drawing of each lane of the multitrack view by its instrument family: the waveform, the notes (voice with its
curve and syllables, the 2 hands, melodic roll, a group's children each in its color, drum rows, one row per percussion
instrument), the state of a lane without notes with its button, the Play along lane and the strip of an open part."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QIcon

from zapada.app.mixer.lane_transcription import LaneNotes, LaneTranscription
from zapada.app.ui import theme
from zapada.app.ui.data_names import percussion_lane_name
from zapada.app.ui.display_format import format_percent
from zapada.app.ui.gpu import QuadBatch, premultiplied
from zapada.app.ui.live_text import translate
from zapada.app.ui.note_gaps import trim_repeated_notes
from zapada.app.viewers.drums.drum_viewer import DRUM_LANES, DrumHits, lane_label
from zapada.app.viewers.note_index import HAND_LEFT, NoteIndex
from zapada.app.viewers.percussion.percussion_viewer import PercussionHits
from zapada.app.viewers.voice.voice_viewer import PitchCurve
from zapada.audio.track_peaks import TrackPeaks
from zapada.audio.track_tree import TrackNode
from zapada.works.multitrack import DRAWING_DRUMS, DRAWING_GROUP, DRAWING_KEYS, DRAWING_PERCUSSION, DRAWING_VOICE

# A lane taller than this draws large (bigger margins, syllables and dots).
BIG_LANE_HEIGHT = 120
# Syllables appear from this lane height on.
MIN_TEXT_LANE_HEIGHT = 46
WAVE_COLUMN = 2.0
WAVE_ALPHA = 0.11
WAVE_ALPHA_BIG = 0.07
WAVE_ALPHA_WITHOUT_NOTES = 0.32
WAVE_ALPHA_STRIP = 0.22
MUTED_LANE_OPACITY = 0.38
STRIP_OTHER_OPACITY = 0.6
STRIKE_SECONDS = 0.12
# Height of a line of the small text: closer drum rows do not label every row.
DRUM_LABEL_LINE_HEIGHT = 13.0
DRUM_LABEL_PRIORITY = tuple(DRUM_LANES.index(name) for name in ("kick", "snare", "hihat", "crash", "ride", "toms"))
DRUM_FULL_VELOCITY = 110
STATE_TEXT_LEFT = 14.0
BUTTON_HEIGHT = 22.0
BUTTON_PADDING = 10.0
PITCH_CURVE_ALPHA = 0.75
# A percussion hit is drawn with at least this share of its brightness, the rest follows its velocity.
PERCUSSION_MIN_BRIGHTNESS = 0.4
# A percussion row keeps a band of this height at its top for its label, and its hits below it: the label never covers
# a hit.
PERCUSSION_LABEL_BAND = 12.0
# A percussion lane with several instruments grows so each row has its label band and room for its hits.
PERCUSSION_ROW_HEIGHT = 26
PERCUSSION_ROWS_PADDING = 20
PERCUSSION_FULL_VELOCITY = 110
DRUM_ROW_TRACKS = {"crash": "crash", "ride": "ride", "hihat": "hi_hat", "toms": "toms", "snare": "snare",
                   "kick": "kick"}


def labeled_rows(rows: int, row_height: float, priority: Sequence[int] = ()) -> list[int]:
    """The rows that carry their label, in row order: all of them when a text line fits in a row; closer rows keep the
    `priority` ones first (then the others, from the top) as long as a label stays one text line away from the labels
    already kept, so no label covers another."""
    order = [row for row in priority if row < rows] + [row for row in range(rows) if row not in priority]
    kept: list[int] = []
    for row in order:
        if all(abs(row - other) * row_height >= DRUM_LABEL_LINE_HEIGHT for other in kept):
            kept.append(row)
    return sorted(kept)


def labeled_drum_rows(rows: int, row_height: float) -> list[int]:
    """The drum rows that carry their label: the most useful drums first (kick, snare, hi-hat, ...)."""
    return labeled_rows(rows, row_height, DRUM_LABEL_PRIORITY)

if TYPE_CHECKING:
    from zapada.app.mixer.tracks_panel import CurationCommand


@dataclass(frozen=True)
class LyricSyllable:
    """A syllable of the lyrics for the bottom of the voice lane, with the hyphen if the word goes on."""

    start: float
    end: float
    label: str


@dataclass
class LaneContent:
    """What a lane draws: the track, its names for the header (functions that build them in the current language, so
    they change when the language changes), color, drawing and range, and the data as it arrives (waveform, notes,
    hits, curve, lyrics, the notes of each child of a group, transcription state)."""

    track: str
    title: Callable[[], str]
    subtitle: Callable[[], str]
    color: QColor
    icon: QIcon
    drawing: str
    range_low: int
    range_high: int
    can_transcribe: bool = True
    peaks: TrackPeaks | None = None
    notes: NoteIndex | None = None
    drum_hits: DrumHits | None = None
    percussion_hits: PercussionHits | None = None
    layers: list[tuple[QColor, NoteIndex]] = field(default_factory=list)
    pitch_curve: PitchCurve | None = None
    syllables: list[LyricSyllable] = field(default_factory=list)
    transcription: LaneTranscription = field(default_factory=lambda: LaneTranscription(LaneNotes.MISSING))
    # The group lanes it sits under (nearest first), whether it is itself a group (its caret folds its children's
    # lanes) and whether it has no part of its own (a family, or a drum piece or percussion instrument: not played
    # alone nor transcribed from its lane).
    families: tuple[str, ...] = ()
    is_group: bool = False
    is_family: bool = False
    # Split or Join of the family or section it stands for (the Tracks panel's commands, asked when the header needs
    # them so they follow the current decisions and language).
    curation_commands: Callable[[], list[CurationCommand]] = lambda: []
    # The node of the track tree the lane stands for: what its menu renames.
    node: TrackNode | None = None

    def minimum_height(self) -> int:
        """The height it needs to stay readable: a percussion lane with several instruments needs a row for each."""
        if self.drawing == DRAWING_PERCUSSION and self.percussion_hits is not None and len(self.percussion_hits):
            rows = len(self.percussion_hits.lane_list)
            return rows * PERCUSSION_ROW_HEIGHT + PERCUSSION_ROWS_PADDING if rows > 1 else 0
        return 0

    def has_drawing(self) -> bool:
        """It has something to draw on top of the waveform."""
        if self.drawing == DRAWING_DRUMS:
            return self.drum_hits is not None and len(self.drum_hits) > 0
        if self.drawing == DRAWING_PERCUSSION:
            return self.percussion_hits is not None and len(self.percussion_hits) > 0
        if self.drawing == DRAWING_GROUP:
            return any(len(notes) for _color, notes in self.layers)
        return self.notes is not None and len(self.notes) > 0


def build_lyric_syllables(syllables: Sequence) -> list[LyricSyllable]:
    """The syllables of the lyrics (TimedSyllable) with their hyphen when the word goes on in the next one."""
    found: list[LyricSyllable] = []
    for position, syllable in enumerate(syllables):
        is_word_end = position + 1 >= len(syllables) or syllables[position + 1].is_word_start
        found.append(LyricSyllable(syllable.start, syllable.end, syllable.text if is_word_end else f"{syllable.text}-"))
    return found


def with_opacity(color: QColor, opacity: float) -> tuple[float, float, float, float]:
    red, green, blue, alpha = premultiplied(color)
    return (red * opacity, green * opacity, blue * opacity, alpha * opacity)


def tinted(color: QColor, alpha: float) -> QColor:
    found = QColor(color)
    found.setAlphaF(max(0.0, min(1.0, alpha)))
    return found


def lane_state_text(transcription: LaneTranscription) -> str:
    if transcription.state == LaneNotes.QUEUED:
        return translate("Multitrack", "Queued for transcription")
    if transcription.state == LaneNotes.RUNNING:
        return translate("Multitrack", "Transcribing... {percent}").format(
            percent=format_percent(transcription.fraction))
    if transcription.state == LaneNotes.FAILED:
        return translate("Multitrack", "Could not transcribe")
    return translate("Multitrack", "No notes yet")


def lane_action_text(transcription: LaneTranscription) -> str:
    """The button of the lane without notes: Retry if it failed, Transcribe if it was never asked for, none while
    running."""
    if transcription.state == LaneNotes.FAILED:
        return translate("Multitrack", "Retry")
    if transcription.state == LaneNotes.MISSING:
        return translate("Multitrack", "Transcribe")
    return ""


def mine_badge_text(guide_percent: int | None) -> str:
    """"Muted" only with the part in MUTED; in GUIDE, the guide with its percentage."""
    if guide_percent is None:
        return translate("Multitrack", "Muted: you play it")
    return translate("Multitrack", "Guide, {percent} %").format(percent=guide_percent)


class LanePaintingMixin:
    """The drawing of the MultitrackCanvas lanes."""

    def _add_lane(self, batch: QuadBatch, lane: LaneContent, position: int, rect: QRectF, now: float) -> None:
        is_mine = lane.track == self.mine_track and not self.is_strip
        is_open = self.is_strip and lane.track == self.open_track
        if is_open:
            background = theme.LANE_OPEN_FILL
        elif is_mine:
            background = theme.LANE_MINE
        elif lane.track == self.selected_track and not self.is_strip:
            background = theme.LANE_SELECTED
        else:
            background = theme.LANE_BACKGROUND_ODD if position % 2 else theme.LANE_BACKGROUND
        batch.add_rect(rect.x(), rect.y(), rect.width(), rect.height(), background)
        self._add_measure_lines(batch, rect)
        if lane.track not in self.audible_tracks:
            opacity = MUTED_LANE_OPACITY
        elif self.is_strip and not is_open:
            opacity = STRIP_OTHER_OPACITY
        else:
            opacity = 1.0
        if self.is_strip:
            self._add_strip_lane(batch, lane, rect, opacity)
        else:
            self._add_lane_content(batch, lane, rect, now, opacity)
        batch.add_rect(rect.x(), rect.bottom(), rect.width(), 1.0, theme.BORDER)
        if is_open:
            for x, y, edge_width, edge_height in ((0.0, rect.y(), rect.width(), 1.0),
                                                  (0.0, rect.bottom() - 1.0, rect.width(), 1.0),
                                                  (0.0, rect.y(), 1.0, rect.height()),
                                                  (rect.right() - 1.0, rect.y(), 1.0, rect.height())):
                batch.add_rect(x, y, edge_width, edge_height, theme.ACCENT)
        if is_mine:
            self._add_mine_badge(batch, rect)

    def _add_measure_lines(self, batch: QuadBatch, rect: QRectF) -> None:
        start, end = self._visible_window()
        visible = self.measure_times[(self.measure_times >= start) & (self.measure_times <= end)]
        if not len(visible):
            return
        xs = np.round((visible - self.time_view.start) / self.time_view.shown_seconds() * rect.width())
        rects = np.column_stack([xs, np.full(len(xs), rect.y()), np.ones(len(xs)), np.full(len(xs), rect.height())])
        batch.add_shapes(rects, premultiplied(theme.LANE_MEASURE_LINE))

    def _add_waveform(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, alpha: float, opacity: float) -> None:
        if lane.peaks is None or not len(lane.peaks.peaks):
            return
        peaks = lane.peaks.peaks
        rate = lane.peaks.peaks_per_second
        width = rect.width()
        seconds_per_pixel = self.time_view.shown_seconds() / max(1.0, width)
        columns = np.arange(0.0, width, WAVE_COLUMN)
        firsts = np.floor((self.time_view.start + columns * seconds_per_pixel) * rate).astype(np.int64)
        valid = (firsts >= 0) & (firsts < len(peaks))
        if not valid.any():
            return
        columns, firsts = columns[valid], firsts[valid]
        last = min(len(peaks), int(np.floor((self.time_view.start + (columns[-1] + WAVE_COLUMN) * seconds_per_pixel)
                                            * rate)) + 1)
        first = int(firsts[0])
        end = min(len(peaks), max(last, int(firsts[-1]) + 1))
        visible = np.append(peaks[first:end], np.float32(0.0))
        values = np.maximum.reduceat(visible, np.append(firsts - first, end - first))[:-1]
        amplitude = np.maximum(0.5, values * (rect.height() / 2 - 3))
        middle = rect.y() + rect.height() / 2
        rects = np.column_stack([columns, middle - amplitude, np.full(len(columns), WAVE_COLUMN - 0.5),
                                 amplitude * 2])
        batch.add_shapes(rects, with_opacity(tinted(lane.color, alpha), opacity))

    def _add_lane_content(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, now: float, opacity: float) -> None:
        is_big = rect.height() > BIG_LANE_HEIGHT
        has_drawing = lane.has_drawing()
        wave_alpha = (WAVE_ALPHA_BIG if is_big else WAVE_ALPHA) if has_drawing else WAVE_ALPHA_WITHOUT_NOTES
        self._add_waveform(batch, lane, rect, wave_alpha, opacity)
        if not has_drawing:
            if not lane.is_family and lane.transcription.state != LaneNotes.HAS_NOTES:
                self._add_lane_state(batch, lane, rect)
            return
        pad = 14.0 if is_big else 4.0
        if lane.drawing == DRAWING_VOICE:
            syllable_height = (30.0 if is_big else 13.0) if rect.height() >= MIN_TEXT_LANE_HEIGHT and lane.syllables \
                else 0.0
            roll = QRectF(rect.x(), rect.y() + pad, rect.width(), rect.height() - pad * 2 - syllable_height)
            self._add_voice_notes(batch, lane, roll, now, opacity)
            if lane.pitch_curve is not None:
                self._add_pitch_curve(batch, lane, roll, is_big, opacity)
            if syllable_height:
                self._add_syllables(lane, rect.bottom() - syllable_height / 2 - (4.0 if is_big else 1.0), now)
        elif lane.drawing == DRAWING_KEYS:
            roll = rect.adjusted(0.0, pad, 0.0, -pad)
            self._add_hand_notes(batch, lane, roll, now, opacity)
        elif lane.drawing == DRAWING_GROUP:
            self._add_group_notes(batch, lane, rect.adjusted(0.0, pad, 0.0, -pad), now, opacity)
        elif lane.drawing == DRAWING_DRUMS:
            self._add_drum_rows(batch, lane, rect, now, is_big, opacity)
        elif lane.drawing == DRAWING_PERCUSSION:
            self._add_percussion_rows(batch, lane, rect, now, is_big, opacity)
        else:
            roll = rect.adjusted(0.0, pad, 0.0, -pad)
            self._add_melodic_notes(batch, lane, roll, now, opacity)

    def _visible_notes(self, lane: LaneContent, notes: NoteIndex | None = None):
        start, end = self._visible_window()
        notes = lane.notes if notes is None else notes
        positions = notes.visible_positions(start, end)
        return positions, notes.take(positions)

    def _note_rects(self, lane: LaneContent, roll: QRectF, starts, ends, pitches) -> np.ndarray:
        span = lane.range_high - lane.range_low + 1
        row = roll.height() / span
        bar_height = min(max(row, 2.0), 9.0)
        clipped = np.clip(pitches, lane.range_low, lane.range_high)
        seconds = self.time_view.shown_seconds()
        x0 = np.maximum(roll.x(), (starts - self.time_view.start) / seconds * roll.width())
        x1 = np.minimum(roll.right(), (ends - self.time_view.start) / seconds * roll.width())
        ys = roll.y() + (lane.range_high - clipped) * row + (row - bar_height) / 2
        widths = trim_repeated_notes(x0, np.maximum(x0 + 1.5, x1 - 0.5), clipped, 1.5) - x0
        return np.column_stack([x0, ys, widths, np.full(len(starts), bar_height)])

    def _add_notes(self, batch: QuadBatch, rects: np.ndarray, colors: np.ndarray) -> None:
        if len(rects):
            batch.add_shapes(rects, colors, radius=float(min(2.0, rects[0, 3] / 2)))

    def _pick_colors(self, choices: list[tuple[np.ndarray, QColor]], default: QColor, count: int,
                     opacity: float) -> np.ndarray:
        """A color per note: the first of `choices` whose mask picks it, otherwise `default`."""
        colors = np.tile(np.array(with_opacity(default, opacity), dtype=np.float32), (count, 1))
        for mask, color in reversed(choices):
            colors[mask] = with_opacity(color, opacity)
        return colors

    def _add_voice_notes(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, now: float, opacity: float) -> None:
        _positions, visible = self._visible_notes(lane)
        sounding = (visible.starts <= now) & (visible.ends > now)
        played = visible.ends <= now
        colors = self._pick_colors([(sounding, theme.mix_colors(theme.NOTE_GLOW, lane.color, 0.7)),
                                    (played, tinted(lane.color, 0.55))], lane.color, len(visible.starts), opacity)
        self._add_notes(batch, self._note_rects(lane, roll, visible.starts, visible.ends, visible.pitches), colors)

    def _add_pitch_curve(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, is_big: bool,
                         opacity: float) -> None:
        start, end = self._visible_window()
        times, midi = lane.pitch_curve.window(start, end)
        keep = ~np.isnan(midi) & (midi >= lane.range_low - 1) & (midi <= lane.range_high + 1)
        times, midi = times[keep], midi[keep]
        stride = max(1, int(len(times) // max(1.0, roll.width())))
        times, midi = times[::stride], midi[::stride]
        if not len(times):
            return
        size = 2.2 if is_big else 1.4
        span = lane.range_high - lane.range_low + 1
        xs = (times - self.time_view.start) / self.time_view.shown_seconds() * roll.width()
        ys = roll.y() + (lane.range_high - midi) / span * roll.height() + roll.height() / span / 2
        rects = np.column_stack([xs - size / 2, ys - size / 2, np.full(len(xs), size), np.full(len(xs), size)])
        batch.add_shapes(rects, with_opacity(tinted(lane.color, PITCH_CURVE_ALPHA), opacity))

    def _add_syllables(self, lane: LaneContent, middle: float, now: float) -> None:
        start, end = self._visible_window(margin=1.0)
        baseline = self._centered_baseline(self._small, middle)
        last_end = -np.inf
        for syllable in lane.syllables:
            if syllable.start < start:
                continue
            if syllable.start > end:
                break
            x = self.x_of(syllable.start)
            if x < last_end + 3 or x < 0:
                continue
            if syllable.start <= now < syllable.end:
                color = theme.ACCENT
            else:
                color = theme.TEXT_FAINT if syllable.end <= now else theme.TEXT_MUTED
            self._text(self._small, syllable.label, x, baseline, color)
            last_end = x + self._text_width(self._small, syllable.label)

    def _add_hand_notes(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, now: float, opacity: float) -> None:
        _positions, visible = self._visible_notes(lane)
        sounding = (visible.starts <= now) & (visible.ends > now)
        hands = visible.hands
        is_left = np.zeros(len(visible.starts), dtype=bool) if hands is None else hands == HAND_LEFT
        colors = self._pick_colors([(sounding & is_left, theme.LEFT_HAND_SOUNDING),
                                    (sounding, theme.RIGHT_HAND_SOUNDING),
                                    (is_left, theme.LEFT_HAND)], theme.RIGHT_HAND, len(visible.starts), opacity)
        self._add_notes(batch, self._note_rects(lane, roll, visible.starts, visible.ends, visible.pitches), colors)

    def _add_melodic_notes(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, now: float,
                           opacity: float) -> None:
        _positions, visible = self._visible_notes(lane)
        sounding = (visible.starts <= now) & (visible.ends > now)
        colors = self._pick_colors([(sounding, theme.mix_colors(theme.NOTE_GLOW, lane.color, 0.7))], lane.color,
                                   len(visible.starts), opacity)
        self._add_notes(batch, self._note_rects(lane, roll, visible.starts, visible.ends, visible.pitches), colors)

    def _add_group_notes(self, batch: QuadBatch, lane: LaneContent, roll: QRectF, now: float, opacity: float) -> None:
        """The notes of every child of the group in one roll, each child in its own color."""
        for color, notes in lane.layers:
            _positions, visible = self._visible_notes(lane, notes)
            sounding = (visible.starts <= now) & (visible.ends > now)
            colors = self._pick_colors([(sounding, theme.mix_colors(theme.NOTE_GLOW, color, 0.7))], color,
                                       len(visible.starts), opacity)
            self._add_notes(batch, self._note_rects(lane, roll, visible.starts, visible.ends, visible.pitches), colors)

    def _add_drum_rows(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, now: float, is_big: bool,
                       opacity: float) -> None:
        hits = lane.drum_hits
        row_colors = np.array([with_opacity(theme.TRACK_COLORS[DRUM_ROW_TRACKS[name]], opacity) for name in DRUM_LANES],
                              dtype=np.float32)
        self._add_hit_rows(batch, rect, now, is_big, hits.starts, hits.lanes, hits.velocities, row_colors,
                           [lane_label(name) for name in DRUM_LANES], DRUM_LABEL_PRIORITY, opacity, False, 0.0)

    def _add_percussion_rows(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, now: float, is_big: bool,
                             opacity: float) -> None:
        """One row per percussion instrument the part has, every hit on its row, brighter the harder it was hit, and the
        row's name in a band of its own above its hits."""
        hits = lane.percussion_hits
        row_colors = np.tile(np.array(with_opacity(lane.color, opacity), dtype=np.float32), (len(hits.lane_list), 1))
        self._add_hit_rows(batch, rect, now, is_big, hits.starts, hits.lanes, hits.velocities, row_colors,
                           [percussion_lane_name(known) for known in hits.lane_list], (), opacity, True,
                           PERCUSSION_LABEL_BAND)

    def _add_hit_rows(self, batch: QuadBatch, rect: QRectF, now: float, is_big: bool, starts: np.ndarray,
                      rows: np.ndarray, velocities: np.ndarray, row_colors: np.ndarray, labels: Sequence[str],
                      label_priority: Sequence[int], opacity: float, is_bright_by_velocity: bool,
                      label_band: float) -> None:
        """Rows of hits (drums, percussion): a dot per hit on its row, larger with its velocity, lit as it strikes.
        With a `label_band`, each row's label sits in a band of that height at its top and the hits below it (when the
        row has room for both); without one, the labels sit on the middle of the rows that `labeled_rows` keeps."""
        count = len(labels)
        pad = 10.0 if is_big else 3.0
        row_height = (rect.height() - pad * 2) / count
        band = label_band if label_band and row_height >= label_band + 6.0 else 0.0
        separators = np.array([[rect.x(), rect.y() + pad + row * row_height, rect.width(), 1.0]
                               for row in range(1, count)]).reshape(-1, 4)
        batch.add_shapes(separators, premultiplied(theme.GRID_FAINT))
        start, end = self._visible_window(margin=0.1)
        first = int(np.searchsorted(starts, start, side="left"))
        last = int(np.searchsorted(starts, end, side="right"))
        times = starts[first:last]
        rows_of_hits = rows[first:last].astype(np.int64)
        strengths = np.minimum(1.0, velocities[first:last].astype(np.float64) / DRUM_FULL_VELOCITY)
        largest = min((row_height - band) * 0.48, 9.0 if is_big else 4.0)
        radii = np.maximum(1.0, largest * (0.35 + 0.65 * strengths))
        xs = (times - self.time_view.start) / self.time_view.shown_seconds() * rect.width()
        ys = rect.y() + pad + rows_of_hits * row_height + band + (row_height - band) / 2
        dots = np.column_stack([xs - radii, ys - radii, radii * 2, radii * 2])
        colors = row_colors[rows_of_hits] if len(rows_of_hits) else np.zeros((0, 4), dtype=np.float32)
        if is_bright_by_velocity:
            colors = colors * (PERCUSSION_MIN_BRIGHTNESS + (1.0 - PERCUSSION_MIN_BRIGHTNESS) * strengths)[:, None] \
                .astype(np.float32)
        is_lit = (now - times >= 0) & (now - times < STRIKE_SECONDS)
        colors[is_lit] = with_opacity(theme.NOTE_GLOW, opacity)
        if len(dots):
            batch.add_shapes(dots, colors, radius=radii)
        if band:
            for row in range(count):
                top = rect.y() + pad + row * row_height + 1.0
                batch.add_rect(rect.x(), top, self._text_width(self._small, labels[row]) + 12.0, band - 1.0,
                               theme.DRUM_LABEL_BACKGROUND)
                self._text(self._small, labels[row], rect.x() + 5.0,
                           self._centered_baseline(self._small, top + band / 2), theme.TEXT_FAINT)
            return
        if row_height < 7 or label_band:
            return
        label_height = min(row_height, 14.0)
        for row in labeled_rows(count, row_height, label_priority):
            middle = rect.y() + pad + row * row_height + row_height / 2
            batch.add_rect(rect.x(), middle - label_height / 2, self._text_width(self._small, labels[row]) + 12.0,
                           label_height, theme.DRUM_LABEL_BACKGROUND)
            self._text(self._small, labels[row], rect.x() + 5.0, self._centered_baseline(self._small, middle + 0.5),
                       theme.TEXT_FAINT)

    def _add_lane_state(self, batch: QuadBatch, lane: LaneContent, rect: QRectF) -> None:
        middle = rect.y() + rect.height() / 2
        message = lane_state_text(lane.transcription)
        self._text(self._state, message, STATE_TEXT_LEFT, self._centered_baseline(self._state, middle),
                   theme.TEXT_MUTED)
        action = lane_action_text(lane.transcription) if lane.can_transcribe else ""
        if not action:
            return
        left = STATE_TEXT_LEFT + self._text_width(self._state, message) + 16.0
        label = f"+ {action}" if lane.transcription.state == LaneNotes.MISSING else action
        self._add_button(batch, label, left, middle, lane.track)

    def _add_button(self, batch: QuadBatch, label: str, left: float, middle: float, key: str,
                    height: float = BUTTON_HEIGHT) -> QRectF:
        """A drawn button (border, fill and text) with its left corner at `left` and centered on `middle`; it stays in
        `_buttons` with `key` so the click finds it."""
        width = self._text_width(self._button, label) + BUTTON_PADDING * 2
        button = QRectF(left, middle - height / 2, width, height)
        batch.add_rect(button.x(), button.y(), button.width(), button.height(), theme.BORDER_STRONG, radius=6.0)
        batch.add_rect(button.x() + 1, button.y() + 1, button.width() - 2, button.height() - 2,
                       theme.SURFACE_RAISED, radius=5.0)
        self._text(self._button, label, left + BUTTON_PADDING, self._centered_baseline(self._button, middle),
                   theme.TEXT)
        self._buttons.append((button, key))
        return button

    def _add_mine_badge(self, batch: QuadBatch, rect: QRectF) -> None:
        label = mine_badge_text(self.mine_guide_percent)
        width = self._text_width(self._small_bold, label) + 12.0
        left = rect.right() - width - 8.0
        batch.add_rect(left, rect.y() + 5.0, width, 16.0, theme.BADGE_FILL, radius=8.0)
        self._text(self._small_bold, label, left + 6.0, self._centered_baseline(self._small_bold, rect.y() + 13.5),
                   theme.ACCENT)

    def _add_strip_lane(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, opacity: float) -> None:
        self._add_waveform(batch, lane, rect, WAVE_ALPHA_STRIP, opacity)
        color = theme.ACCENT if lane.drawing == DRAWING_KEYS else lane.color
        if lane.drawing == DRAWING_DRUMS and lane.drum_hits is not None and len(lane.drum_hits):
            self._add_strip_hits(batch, rect, lane.drum_hits.starts, lane.drum_hits.lanes, len(DRUM_LANES), color,
                                 opacity)
        elif lane.drawing == DRAWING_PERCUSSION and lane.percussion_hits is not None and len(lane.percussion_hits):
            hits = lane.percussion_hits
            self._add_strip_hits(batch, rect, hits.starts, hits.lanes, len(hits.lane_list), color, opacity)
        elif lane.drawing == DRAWING_GROUP:
            for layer_color, notes in lane.layers:
                self._add_strip_notes(batch, lane, rect, notes, layer_color, opacity)
        elif lane.notes is not None and len(lane.notes):
            self._add_strip_notes(batch, lane, rect, lane.notes, color, opacity)

    def _add_strip_hits(self, batch: QuadBatch, rect: QRectF, starts: np.ndarray, rows: np.ndarray, count: int,
                        color: QColor, opacity: float) -> None:
        start, end = self._visible_window(margin=0.1)
        first = int(np.searchsorted(starts, start, side="left"))
        last = int(np.searchsorted(starts, end, side="right"))
        xs = (starts[first:last] - self.time_view.start) / self.time_view.shown_seconds() * rect.width()
        ys = rect.y() + 2 + (count - 1 - rows[first:last]) / count * (rect.height() - 4)
        batch.add_shapes(np.column_stack([xs, ys, np.full(len(xs), 1.5), np.full(len(xs), 1.5)]),
                         with_opacity(color, opacity))

    def _add_strip_notes(self, batch: QuadBatch, lane: LaneContent, rect: QRectF, notes: NoteIndex, color: QColor,
                         opacity: float) -> None:
        seconds = self.time_view.shown_seconds()
        _positions, visible = self._visible_notes(lane, notes)
        span = lane.range_high - lane.range_low + 1
        xs = (visible.starts - self.time_view.start) / seconds * rect.width()
        ys = rect.y() + 2 + (lane.range_high - np.clip(visible.pitches, lane.range_low, lane.range_high)) / span \
            * (rect.height() - 4)
        widths = trim_repeated_notes(xs, xs + np.maximum(1.0, (visible.ends - visible.starts) / seconds * rect.width()),
                                     visible.pitches) - xs
        batch.add_shapes(np.column_stack([xs, ys, widths, np.full(len(xs), 1.5)]), with_opacity(color, opacity))
