"""The right panel of the string viewers: the current chord with its shape and the next one (guitar and
ukulele), the big note with its string, fret, finger and function (bass), or the note with its string, finger and
position (bowed)."""
from __future__ import annotations

import numpy as np

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch
from zapada.app.ui.live_text import translate
from zapada.app.viewers.approach_cues import UPCOMING
from zapada.app.viewers.note_index import pitch_class_name, pitch_name
from zapada.app.viewers.score.chord_panel import QUALITY_LABELS
from zapada.app.viewers.strings.string_layout import (
    BASS_KIND,
    CHORD_BOX_FRETS,
    DOT_INK,
    FRET_COLOR,
    FRET_NUMBER_HEIGHT,
    GUITAR_KIND,
    MARGIN,
    PANEL_GAP,
    PANEL_WIDTH,
    STRING_COLOR,
    STRUM_LANE,
    UKULELE_KIND,
    Board,
    position_name,
    role_name,
)
from zapada.instruments.string_notes import DOWN, UP, interval_label, next_chord
from zapada.instruments.tablature import ONSET_TOLERANCE_SECONDS
from zapada.score.harmony import ChordReading


class StringPanelScene:
    """The panel part of `StringViewerScene`: it reads the scene state and adds its shapes to the batch."""

    def _paint_panel(self, batch: QuadBatch, board: Board, now: float, sounding: np.ndarray,
                     chord: ChordReading | None, ratio: float) -> None:
        left = self.width() - PANEL_WIDTH + 8
        batch.add_rect(left - PANEL_GAP, MARGIN, 1.0, board.bottom + FRET_NUMBER_HEIGHT - MARGIN, theme.BORDER)
        top = board.top
        if self.kind in (GUITAR_KIND, UKULELE_KIND):
            self._paint_chord_panel(batch, left, top, now, sounding, chord, ratio)
        else:
            self._paint_note_panel(batch, left, top, now, sounding, chord, ratio)

    def _paint_chord_panel(self, batch: QuadBatch, left: float, top: float, now: float, sounding: np.ndarray,
                           chord: ChordReading | None, ratio: float) -> None:
        notes = self.scene.notes
        if chord is None:
            if len(sounding):
                index = int(sounding[-1])
                self._big.add_text(batch, pitch_name(int(notes.pitches[index])), left, top + 40, theme.TEXT, ratio)
                self._caption.add_text(batch, self._place_text(index), left, top + 64, theme.TEXT_MUTED, ratio)
            return
        self._big.add_text(batch, self._chord_text(chord.symbol), left, top + 40, theme.TEXT, ratio)
        quality = QUALITY_LABELS.get(chord.quality)
        if quality:
            self._caption.add_text(batch, translate("ChordPanel", quality), left, top + 64,
                                   theme.TEXT_MUTED, ratio)
        shape = self._shape_of([int(index) for index in sounding]) or self._event_shape(notes.current_event(now))
        self._paint_chord_box(batch, left + 12, top + 104, 100, 104, shape, True, ratio)
        # The chord to come and its shape, unless Upcoming is off (No cue: played from memory or by ear).
        following = next_chord(notes, now, chord) if UPCOMING.is_shown else None
        if following is not None:
            self._title.add_text(batch, translate("StringViewer", "Next"), left + 146, top + 96, theme.TEXT_FAINT,
                                 ratio)
            self._medium.add_text(batch, self._chord_text(following[1].symbol), left + 146, top + 116, theme.TEXT_MUTED,
                                  ratio)
            self._paint_chord_box(batch, left + 146, top + 148, 60, 60, self._event_shape(following[0]), False, ratio)
        if self.lane == STRUM_LANE and len(self.scene.strums):
            pattern = " ".join({DOWN: "↓", UP: "↑"}.get(slot, "·") for slot in self.scene.strums.pattern)
            self._title.add_text(batch, translate("StringViewer", "Suggested pattern"), left, top + 236,
                                 theme.TEXT_FAINT, ratio)
            self._medium.add_text(batch, pattern, left, top + 258, theme.TEXT, ratio)

    def _paint_note_panel(self, batch: QuadBatch, left: float, top: float, now: float, sounding: np.ndarray,
                          chord: ChordReading | None, ratio: float) -> None:
        notes = self.scene.notes
        if not len(sounding):
            return
        index = int(sounding[0])
        midi = int(notes.pitches[index])
        self._big.add_text(batch, pitch_name(midi), left, top + 40, theme.TEXT, ratio)
        self._caption.add_text(batch, self._place_text(index), left, top + 64, theme.TEXT_MUTED, ratio)
        if self.is_bowed and len(sounding) > 1:
            partner = int(sounding[1])
            text = translate("StringViewer", "Double stop {note}: {place}").format(
                note=pitch_name(int(notes.pitches[partner])), place=self._place_text(partner))
            self._caption.add_text(batch, text, left, top + 84, theme.TEXT_MUTED, ratio)
        if self.kind == BASS_KIND:
            self._title.add_text(batch, translate("StringViewer", "CHORD"), left, top + 104, theme.TEXT_FAINT, ratio)
            if chord is not None:
                role = interval_label(midi, chord)
                text = translate("StringViewer", "{chord}: it is {role}").format(chord=self._chord_text(chord.symbol),
                                                                                  role=role_name(role))
                self._medium.add_text(batch, text, left, top + 128, theme.TEXT, ratio)
            else:
                self._caption.add_text(batch, translate("StringViewer", "No chord to compare"), left, top + 128,
                                       theme.TEXT_MUTED, ratio)
        else:
            self._title.add_text(batch, translate("StringViewer", "POSITION"), left, top + 104, theme.TEXT_FAINT, ratio)
            position = int(notes.hand_positions[index])
            text = position_name(position) if position else translate("StringViewer", "Open string")
            self._medium.add_text(batch, text, left, top + 128, theme.TEXT, ratio)
        names = self.next_note_names(now)
        if names:
            text = translate("StringViewer", "Next {notes}").format(notes=", ".join(names))
            self._caption.add_text(batch, text, left, top + 156, theme.TEXT_MUTED, ratio)

    def _place_text(self, index: int) -> str:
        """String, fret and finger of a note ("String E, fret 8, finger 4")."""
        notes = self.scene.notes
        string = pitch_class_name(self.scene.tuning[int(notes.strings[index])])
        finger = int(notes.fingers[index])
        if finger == 0:
            return translate("StringViewer", "String {string}, open").format(string=string)
        if self.is_bowed:
            return translate("StringViewer", "String {string}, finger {finger}").format(string=string, finger=finger)
        return translate("StringViewer", "String {string}, fret {fret}, finger {finger}").format(
            string=string, fret=int(notes.frets[index]), finger=finger)

    def _shape_of(self, indexes: list[int]) -> dict[int, tuple[int, int]]:
        """String -> (fret, finger) of some notes."""
        notes = self.scene.notes
        return {int(notes.strings[index]): (int(notes.frets[index]), int(notes.fingers[index])) for index in indexes}

    def _event_shape(self, event: int) -> dict[int, tuple[int, int]]:
        """The shape that sounds just as an attack starts (in an arpeggio, with the notes still sounding)."""
        if event < 0:
            return {}
        notes = self.scene.notes
        moment = float(notes.event_starts[event]) + ONSET_TOLERANCE_SECONDS
        return self._shape_of([int(index) for index in notes.sounding(moment)])

    def _paint_chord_box(self, batch: QuadBatch, left: float, top: float, width: float, height: float,
                         shape: dict[int, tuple[int, int]], is_large: bool, ratio: float) -> None:
        """The chord shape: the strings vertical (the lowest on the left), 4 frets from the lowest pressed one, a dot
        per pressed note (with its finger on the big one), "o" open and "x" on the ones that do not sound."""
        strings = len(self.scene.tuning)
        if strings < 2 or not shape:
            return
        fretted = [fret for fret, finger in shape.values() if finger]
        base = min(fretted) if fretted and max(fretted) > CHORD_BOX_FRETS else 1
        column = width / (strings - 1)
        row = height / CHORD_BOX_FRETS
        if base == 1:
            batch.add_rect(left, top - 4, width, 4, theme.KEY_WHITE_SHADE)
        else:
            self._title.add_text(batch, str(base), left - 18, top + row * 0.5 + 4, theme.TEXT_FAINT, ratio)
        for line in range(CHORD_BOX_FRETS + 1):
            batch.add_rect(left, top + line * row - 0.75, width, 1.5, FRET_COLOR)
        radius = 9.0 if is_large else 6.0
        for string in range(strings):
            x = left + string * column
            batch.add_rect(x - 0.6, top, 1.2, height, STRING_COLOR)
            if string not in shape:
                self._centered(self._title, batch, "x", x, top - 9, theme.TEXT_FAINT, ratio)
                continue
            fret, finger = shape[string]
            if not finger:
                batch.add_rect(x - 4.5, top - 17, 9, 9, self.color, 4.5)
                batch.add_rect(x - 3, top - 15.5, 6, 6, theme.SURFACE, 3.0)
                continue
            y = top + (fret - base + 0.5) * row
            batch.add_rect(x - radius, y - radius, 2 * radius, 2 * radius, self.color, radius)
            if is_large:
                self._centered(self._title, batch, str(finger), x, y + 4, DOT_INK, ratio)
