"""Stradella bass, the left hand of the piano accordion: which of the 120 buttons plays each low note or chord.

Layout (source: Wikipedia, "Stradella bass system", https://en.wikipedia.org/wiki/Stradella_bass_system, the standard
120-bass layout): 20 columns along the circle of fifths, from B double flat to A sharp, C in the tenth, and 6 rows from
the bellows: counterbass (a major third above the bass of its column), bass, major chord, minor chord, seventh chord
(root, third and minor seventh, without the fifth) and diminished seventh chord (root, minor third and diminished
seventh, without the diminished fifth). The bass and counterbass buttons sound the note in several octaves at once, so
only the pitch class counts; the chord buttons sound in a single middle octave. Which reed bank sounds is left out.

Assignment, per attack (the notes of the left hand that start together): a single note (or the same note in several
octaves) goes to the bass or counterbass button of its pitch class closest to the previous button (the counterbass
costs a little more, the bass row is the home of the hand, and the first button of the hand is a bass); notes that
form one of the four chords (the root, its third and any of the other chord notes) go to the chord button of their
root, and a low note at least a fifth under a chord goes to its own bass button; what forms no chord gives one bass
button per pitch class. Among equal buttons (the outer columns repeat 8 pitch classes) the one closest to the previous
button of the hand is chosen. Which button a player prefers is not confirmed by a musician (musician_review). Pure
logic, no interface.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

ROW_COUNTERBASS = "counterbass"
ROW_BASS = "bass"
ROW_MAJOR = "major"
ROW_MINOR = "minor"
ROW_SEVENTH = "seventh"
ROW_DIMINISHED = "diminished"
# From the bellows outward.
ROWS = (ROW_COUNTERBASS, ROW_BASS, ROW_MAJOR, ROW_MINOR, ROW_SEVENTH, ROW_DIMINISHED)
CHORD_ROWS = (ROW_MAJOR, ROW_MINOR, ROW_SEVENTH, ROW_DIMINISHED)
# The bass of each column, along the circle of fifths.
COLUMN_NAMES = ("Bbb", "Fb", "Cb", "Gb", "Db", "Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#", "G#",
                "D#", "A#")
COLUMN_COUNT = len(COLUMN_NAMES)
C_COLUMN = COLUMN_NAMES.index("C")
FIFTH = 7
COUNTERBASS_INTERVAL = 4
# Intervals over the root each button sounds.
CHORD_INTERVALS = {ROW_MAJOR: (0, 4, 7), ROW_MINOR: (0, 3, 7), ROW_SEVENTH: (0, 4, 10), ROW_DIMINISHED: (0, 3, 9)}
# The intervals a played chord may have to be read as that button (the button leaves out a note of some of them) and
# those it must have (root and third; the seventh and the diminished also their own note), most specific first.
CHORD_TEMPLATES = (
    (ROW_SEVENTH, frozenset({0, 4, 7, 10}), frozenset({0, 4, 10})),
    (ROW_DIMINISHED, frozenset({0, 3, 6, 9}), frozenset({0, 3})),
    (ROW_MAJOR, frozenset({0, 4, 7}), frozenset({0, 4})),
    (ROW_MINOR, frozenset({0, 3, 7}), frozenset({0, 3})),
)
DIMINISHED_MARKS = frozenset({6, 9})  # a diminished chord has its fifth or its seventh, or it is a minor third
# Extra cost of a counterbass over a bass button at the same distance, in columns.
COUNTERBASS_COST = 1.5
# A low note at least this far below the rest is a bass of its own under the chord.
SEPARATE_BASS_SEMITONES = 7


def column_pitch_class(column: int) -> int:
    """The pitch class (0 is C) of the bass of a column."""
    return (column - C_COLUMN) * FIFTH % 12


@dataclass(frozen=True)
class StradellaButton:
    """A button: its row (ROWS) and column (0 to 19, C_COLUMN is C)."""

    row: str
    column: int

    @property
    def root_name(self) -> str:
        """The name of the bass of its column (the root of its chord)."""
        return COLUMN_NAMES[self.column]

    @property
    def pitch_classes(self) -> tuple[int, ...]:
        """The pitch classes it sounds."""
        root = column_pitch_class(self.column)
        if self.row == ROW_COUNTERBASS:
            return ((root + COUNTERBASS_INTERVAL) % 12,)
        if self.row == ROW_BASS:
            return (root,)
        return tuple((root + interval) % 12 for interval in CHORD_INTERVALS[self.row])

    @property
    def is_chord(self) -> bool:
        return self.row in CHORD_ROWS


def columns_of(pitch_class: int) -> tuple[int, ...]:
    """The columns whose bass is that pitch class (1 or 2)."""
    return tuple(column for column in range(COLUMN_COUNT) if column_pitch_class(column) == pitch_class % 12)


def _nearest(columns: Sequence[int], anchor: int | None) -> int:
    anchor = C_COLUMN if anchor is None else anchor
    return min(columns, key=lambda column: (abs(column - anchor), abs(column - C_COLUMN)))


def bass_button(pitch_class: int, anchor: int | None) -> StradellaButton:
    """The bass or counterbass button of a pitch class closest to the column `anchor`; with no anchor (the first
    button of the hand) the bass closest to C."""
    if anchor is None:
        return StradellaButton(ROW_BASS, _nearest(columns_of(pitch_class), C_COLUMN))
    candidates = [(abs(column - anchor), abs(column - C_COLUMN), StradellaButton(ROW_BASS, column))
                  for column in columns_of(pitch_class)]
    candidates += [(abs(column - anchor) + COUNTERBASS_COST, abs(column - C_COLUMN),
                    StradellaButton(ROW_COUNTERBASS, column))
                   for column in columns_of(pitch_class - COUNTERBASS_INTERVAL)]
    return min(candidates, key=lambda candidate: candidate[:2])[2]


def chord_row(pitch_classes: set[int], root: int) -> str | None:
    """The chord row that plays those pitch classes with that root, or None."""
    intervals = {(pitch_class - root) % 12 for pitch_class in pitch_classes}
    for row, allowed, required in CHORD_TEMPLATES:
        if not intervals <= allowed or not required <= intervals:
            continue
        if row == ROW_DIMINISHED and len(intervals) > 2 and not intervals & DIMINISHED_MARKS:
            continue
        return row
    return None


def match_chord(pitches: Sequence[int]) -> tuple[str, int] | None:
    """(row, root pitch class) of the chord button that plays those notes, the lowest note as the root first; None
    if they are fewer than 2 pitch classes or form none of the four chords."""
    pitch_classes = {pitch % 12 for pitch in pitches}
    if len(pitch_classes) < 2:
        return None
    for root in dict.fromkeys(pitch % 12 for pitch in sorted(pitches)):
        row = chord_row(pitch_classes, root)
        if row is not None:
            return row, root
    return None


StradellaPress = tuple[StradellaButton, tuple[int, ...]]


def _assign_attack(pitches: Sequence[int], anchor: int | None) -> list[StradellaPress]:
    order = sorted(range(len(pitches)), key=lambda position: pitches[position])
    pitch_classes = {pitch % 12 for pitch in pitches}
    if len(pitch_classes) == 1:
        return [(bass_button(pitches[order[0]], anchor), tuple(order))]
    lowest = order[0]
    rest = order[1:]
    is_separate_bass = pitches[rest[0]] - pitches[lowest] >= SEPARATE_BASS_SEMITONES
    upper = match_chord([pitches[position] for position in rest])
    whole = match_chord(pitches)
    if whole is not None and not (is_separate_bass and upper is not None):
        row, root = whole
        return [(StradellaButton(row, _nearest(columns_of(root), anchor)), tuple(order))]
    if upper is not None:
        # The chord has at least 2 pitch classes, so it keeps a note other than the bass; an upper note with the pitch
        # class of the bass goes with the chord if the chord button sounds it, with the bass otherwise.
        bass = bass_button(pitches[lowest], anchor)
        row, root = upper
        chord = StradellaButton(row, _nearest(columns_of(root), bass.column))
        doubled = tuple(position for position in rest if pitches[position] % 12 == pitches[lowest] % 12
                        and pitches[position] % 12 not in chord.pitch_classes)
        return [(bass, (lowest, *doubled)), (chord, tuple(position for position in rest if position not in doubled))]
    presses: list[StradellaPress] = []
    by_class: dict[int, list[int]] = {}
    for position in order:
        by_class.setdefault(pitches[position] % 12, []).append(position)
    for positions in by_class.values():
        button = bass_button(pitches[positions[0]], anchor)
        anchor = button.column
        presses.append((button, tuple(positions)))
    return presses


def assign_stradella(attacks: Sequence[Sequence[int]]) -> list[list[StradellaPress]]:
    """The buttons of each attack of the left hand (its MIDI pitches): per attack, (button, positions of the notes of
    the attack it plays), the lowest notes first. Every note is played by exactly one button."""
    anchor = None
    assigned = []
    for pitches in attacks:
        presses = _assign_attack(list(pitches), anchor) if len(pitches) else []
        if presses:
            anchor = presses[0][0].column
        assigned.append(presses)
    return assigned
