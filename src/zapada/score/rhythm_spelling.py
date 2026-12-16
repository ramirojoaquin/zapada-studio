"""Rhythm spelling: where a note or a rest of a bar is cut (and tied) so it reads as the meter asks. Positions are in
quarter notes from the start of the bar, the beat is the quarter note. Pure logic.

Notes: one that starts off the beat and reaches the next beat is cut at that beat; in a 4-beat bar one that starts on
beat 2 or 4 does not cross the middle of the bar (beat 3); from beat 1 or 3 it is written whole (a half, a dotted half,
a whole note), tied over the rest when its length has no single value.

Rests: a bar of silence is one whole-bar rest; otherwise a rest never crosses a beat, except the half rest of each half
of a 4-beat bar (beats 1 and 2, or 3 and 4).
"""
from __future__ import annotations

import math
from fractions import Fraction

DUPLE_METER = 4
HALF_BAR = Fraction(2)


def _next_beat(position: Fraction) -> Fraction:
    return Fraction(math.floor(position) + 1)


def spell_note(start: Fraction, end: Fraction, meter: int) -> list[tuple[Fraction, Fraction]]:
    """The pieces (start, end) a note held from `start` to `end` is written with."""
    pieces = []
    position = start
    while position < end:
        if position.denominator != 1:
            cut = min(end, _next_beat(position))
        elif meter == DUPLE_METER and position % 2 == 1 and position < HALF_BAR < end:
            cut = HALF_BAR
        else:
            cut = end
        pieces.append((position, cut))
        position = cut
    return pieces


def spell_rest(start: Fraction, end: Fraction, meter: int, bar_length: Fraction) -> list[tuple[Fraction, Fraction]]:
    """The rests (start, end) a silence from `start` to `end` is written with."""
    if start == 0 and end == bar_length:
        return [(start, end)]
    pieces = []
    position = start
    while position < end:
        is_half = (meter == DUPLE_METER and bar_length == meter and position.denominator == 1 and position % 2 == 0
                   and position + 2 <= end)
        cut = position + 2 if is_half else min(end, _next_beat(position))
        pieces.append((position, cut))
        position = cut
    return pieces
