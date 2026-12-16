"""What the string viewers share: the kinds, the label modes and the lanes, the sizes and colors of the
fingerboard, and its geometry on screen (`Board`)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.instruments.bowed import FINGER_SEMITONES, POSITION_SHIFT_SEMITONES, POSITIONS

GUITAR_KIND, BASS_KIND, UKULELE_KIND, BOWED_KIND = "guitar", "bass", "ukulele", "bowed"
FINGERS, NOTES, INTERVALS = "fingers", "notes", "intervals"
TABLATURE_LANE, STRUM_LANE, NOTE_LANE = "tablature", "strum", "notes"
VISIBLE_FRETS = 15
BOWED_SEMITONES = FINGER_SEMITONES[4] + POSITION_SHIFT_SEMITONES * (POSITIONS[-1] - 1) + 1
INLAY_FRETS = (3, 5, 7, 9, 15, 17, 19, 21)
DOUBLE_INLAY_FRETS = (12, 24)
BOWED_POSITION_LABELS = (3, 5)
# Sizes in logical pixels.
MARGIN = 16
LEGEND_HEIGHT = 28
OPEN_COLUMN = 46  # left of the nut: the chip of each open string, with its name
OPEN_CHIP_RADIUS = 11
FRET_NUMBER_HEIGHT = 22
PANEL_WIDTH = 250
LANE_ROW_SPACING = 28.0  # between the note of the line and its double stop in the notes lane
PANEL_GAP = 24
MIN_PANEL_WIDTH = 760  # narrower, the panel does not fit and only the fingerboard with its lane remains
MIN_FULL_HEIGHT = 250  # lower, the viewer turns compact on its own
MAX_STRING_GAP = 40
LANE_CAPTION_HEIGHT = 24
MIN_LANE_HEIGHT = 84
MIN_BOARD_AREA = 120  # the least the fingerboard keeps (strings and fret numbers) when the lane is dragged taller
# Top roll in Falling: its share of the viewer height, with a minimum and a maximum.
FALLING_SHARE = 0.4
FALLING_MIN_HEIGHT = 130
FALLING_MAX_HEIGHT = 240
TAB_MAX_STRING_GAP = 40.0
# Height the right panel asks for below the top edge of the fingerboard: chord with its shape and the strum pattern
# (guitar and ukulele) or big note with its 3 lines (bass and bowed).
CHORD_PANEL_HEIGHT = 270
NOTE_PANEL_HEIGHT = 170
MIN_CHORD_NAME_GAP = 90
DOT_RADIUS = 13
OPEN_DOT_RADIUS = 10
NEXT_DOT_RADIUS = 12
ALTERNATIVE_RING_RADIUS = 10
ALTERNATIVE_DASHES = 9
DASH_BEADS = 4
DASH_ARC = 0.42  # radians of each dash; the gap between dashes is the rest of its share of the circle
NEXT_RING_WIDTH = 1.5
MAX_ALTERNATIVE_NOTES = 2
UPCOMING_NOTES = 3
TAB_NOTE_HEIGHT = 18
TAB_NOTE_PADDING = 5
CHORD_BOX_FRETS = 4
DOT_INK = theme.ON_DATA
# Vibrating span: from where it is pressed to the bridge. Strength from velocity (0, unknown, counts as half) and decay
# in the last stretch of the note. The span is flat because a wave shape with 6 sounding strings added about 5 ms per
# frame (350 more rectangles) against 0.3 ms for the flat span.
UNKNOWN_VELOCITY = 80
MIN_VIBRATION_STRENGTH = 0.4
VIBRATION_FADE_SECONDS = 0.4
STRING_COLOR = theme.STRING_LINE
FRET_COLOR = theme.FRET
FRETLESS_LINE_COLOR = theme.FRETLESS_LINE
BOARD_COLOR = theme.FRETBOARD
INLAY_COLOR = theme.INLAY
PAST_SHADE = theme.PAST_SHADE
TAB_LINE = theme.TAB_LINE
DASH_ANGLES = (2 * np.pi * np.arange(ALTERNATIVE_DASHES)[:, None] / ALTERNATIVE_DASHES
               + DASH_ARC * np.linspace(-0.5, 0.5, DASH_BEADS)[None, :]).ravel()
DASH_COS, DASH_SIN = np.cos(DASH_ANGLES), np.sin(DASH_ANGLES)
RING_ANGLES = 2 * np.pi * np.arange(64) / 64
RING_COS, RING_SIN = np.cos(RING_ANGLES), np.sin(RING_ANGLES)
ORDINALS = {1: "1st", 2: "2nd", 3: "3rd"}


# With the context written in each call, pyside6-lupdate extracts the texts of the scene.
def english_ordinal(number: int) -> str:
    return ORDINALS.get(number, f"{number}th")


def position_name(position: int) -> str:
    """The hand position on the bowed strings: "1st position", "3rd position"... (0 is open)."""
    # English uses the ordinal ("3rd position"); Spanish, the number ("3.ª posición").
    return translate("StringViewer", "{ordinal} position").format(ordinal=english_ordinal(position), number=position)


def role_name(role: str) -> str:
    """The function of a note in the chord, for the bass panel: "the root", "the 3rd", "the 11th"... (the accidental
    is already in the chord symbol)."""
    if role == "R":
        return translate("StringViewer", "the root")
    degree = int("".join(character for character in role if character.isdigit()))  # "b7", "maj7", "#11"...
    return translate("StringViewer", "the {ordinal}").format(ordinal=english_ordinal(degree), number=degree)


def fret_x(fret: float, nut: float, length: float, count: int) -> float:
    """The x of a fret (0 the nut) by the equal temperament rule: each fret is narrower."""
    return nut + length * (1 - 2 ** (-fret / 12)) / (1 - 2 ** (-count / 12))


@dataclass(frozen=True)
class AlternativePlace:
    """Another string and fret that give the note `main` (an index into the notes), drawn faint while it sounds."""

    main: int
    string: int
    fret: int


@dataclass(frozen=True)
class Board:
    """The fingerboard on screen: where it is, which frets it shows and the height of each string."""

    left: float
    top: float
    right: float
    bottom: float
    nut: float
    first_fret: int
    count: int
    string_ys: tuple[float, ...]

    def string_spacing(self) -> float:
        """The distance between 2 neighboring strings (the closest pair); the board's height with a single string."""
        gaps = [abs(lower - upper) for upper, lower in zip(self.string_ys, self.string_ys[1:], strict=False)]
        return min(gaps) if gaps else self.bottom - self.top

    def fret_line_x(self, fret: int) -> float:
        return fret_x(fret - self.first_fret, self.nut, self.right - self.nut, self.count)

    def note_x(self, fret: int, is_bowed: bool) -> float:
        """Where it is pressed: between two frets; on the bowed ones, at the exact point of the pitch; open, before
        the nut."""
        if fret <= 0 or (fret <= self.first_fret and not is_bowed):
            return self.nut - OPEN_COLUMN / 2 - 4
        if is_bowed:
            return self.fret_line_x(fret)
        return (self.fret_line_x(fret - 1) + self.fret_line_x(fret)) / 2
