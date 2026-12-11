"""Chromatic button accordion, right hand (VIS-27): button per note with a lowest-cost path (Viterbi).

Layout (sources: Dan Lindgren, "Piano Accordion vs. Chromatic Button Accordion", cited by Wikipedia,
https://en.wikipedia.org/wiki/Chromatic_button_accordion; Nydana, "CBA-C vs. CBA-B", https://nydana.se/accordion.html;
Ian Henry, "keyboardion", https://ianthehenry.com/posts/keyboardion/): the buttons line up in columns that rise by
minor thirds (+3 semitones) and each neighboring row is a semitone higher or lower, so 3 rows together give the full
chromatic scale and each note is on only 1 button. A 5-row accordion repeats rows 1 and 2 in rows 4 and 5 (one column
higher) to have 2 buttons on those notes. C system: in the column that rises from B3 rows 1, 2 and 3 are B, C and C#.
B system: the row order is reversed (3, 2 and 1 are B, C and C#). Which row carries which note is not confirmed
against a manufacturer's chart (musician_review). The range (F3 to A#6) is approximate, like the sheet's.

Tablature numbering: within each row, from 1 on the lowest note to N on the highest. There is no established
numbering for the chromatic accordion (the existing numeric tablatures are for the diatonic one, CADB); this is
Zapada Studio's and it is always drawn together with the row number.

Cost: the distance between buttons on the hand (row and height in units of button spacing), without penalizing the
first note. Pure logic, no interface.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cache

from zapada.instruments.viterbi import cheapest_path

SYSTEM_C = "C"
SYSTEM_B = "B"
SYSTEMS = (SYSTEM_C, SYSTEM_B)
ROW_COUNTS = (3, 5)
DEFAULT_SYSTEM = SYSTEM_C
DEFAULT_ROW_COUNT = 5
LOWEST_MIDI = 53
HIGHEST_MIDI = 94
COLUMN_SEMITONES = 3
# Semitones each row adds over its column's base note (rows 4 and 5 repeat 1 and 2, one column higher).
ROW_OFFSETS = {SYSTEM_C: (0, 1, 2, 3, 4), SYSTEM_B: (2, 1, 0, 5, 4)}
ROW_SPACING = 1.0
FIRST_COLUMN = -1


@dataclass(frozen=True)
class AccordionButton:
    """A button: row (1 to 5), number within the row (1 the lowest), MIDI note and drawn position (x per row, y upward
    by pitch, in button spacings)."""

    row: int
    number: int
    midi: int
    x: float
    y: float


@cache
def load_buttons(system: str, row_count: int) -> tuple[AccordionButton, ...]:
    """The buttons of a system (C or B) of 3 or 5 rows, by row and from low to high."""
    if system not in SYSTEMS:
        raise ValueError(f"sistema de acordeón desconocido: {system!r}")
    if row_count not in ROW_COUNTS:
        raise ValueError(f"filas de acordeón no válidas: {row_count}")
    buttons = []
    for row in range(1, row_count + 1):
        offset = ROW_OFFSETS[system][row - 1]
        midis = (LOWEST_MIDI + COLUMN_SEMITONES * column + offset for column in range(FIRST_COLUMN, 20))
        in_range = [midi for midi in midis if LOWEST_MIDI <= midi <= HIGHEST_MIDI]
        for number, midi in enumerate(in_range, start=1):
            buttons.append(AccordionButton(row, number, midi, (row - 1) * ROW_SPACING, midi / COLUMN_SEMITONES))
    return tuple(buttons)



def buttons_for(system: str, row_count: int, midi: int) -> tuple[AccordionButton, ...]:
    """All the buttons that give a note (1 in 3 rows; 1 or 2 in 5)."""
    return tuple(button for button in load_buttons(system, row_count) if button.midi == midi)


def hand_distance(first: AccordionButton, second: AccordionButton) -> float:
    return math.hypot(first.x - second.x, first.y - second.y)


def assign_buttons(midis: list[int] | tuple[int, ...], system: str = DEFAULT_SYSTEM,
                   row_count: int = DEFAULT_ROW_COUNT) -> tuple[tuple[AccordionButton, tuple[AccordionButton, ...]],
                                                                ...]:
    """For each note of a sequence, (the chosen button, the other buttons that give the note), with the shortest hand
    distance path. Raises ValueError if a note does not exist on the instrument."""
    states = []
    for midi in midis:
        options = buttons_for(system, row_count, midi)
        if not options:
            raise ValueError(f"la nota {midi} no existe en el acordeón de botones")
        states.append(options)
    chosen = cheapest_path(states, lambda button: 0.0, hand_distance)
    return tuple((options[index], tuple(button for button in options if button is not options[index]))
                 for options, index in zip(states, chosen, strict=True))
