"""Two voices on one staff where the lines move independently. Pure logic over quantized notes.

Written as stacked chords, a note held while others move is cut at the next onset (a held bass under a moving melody
loses its length, or the melody is buried in repeated chords). A note is held when it lasts at least `HELD_BEATS`
and `HELD_ONSETS` other onsets start while it sounds: held notes form one voice and the rest the other. A bar with
both is written with 2 voices (the higher one with stems up); a bar with only one of them stays a single voice.
"""
from __future__ import annotations

from bisect import bisect_right
from fractions import Fraction

from omr_tools.grid import QuantizedNote

HELD_BEATS = Fraction(1)
HELD_ONSETS = 2


def held_flags(notes: list[QuantizedNote]) -> list[bool]:
    """Whether each note is held under others (see the module notes)."""
    onsets = sorted({note.start for note in notes})
    flags = []
    for note in notes:
        inside = bisect_right(onsets, note.end - Fraction(1, 8)) - bisect_right(onsets, note.start)
        flags.append(note.end - note.start >= HELD_BEATS and inside >= HELD_ONSETS)
    return flags


def split_voices(notes: list[QuantizedNote]) -> tuple[list[QuantizedNote], list[QuantizedNote]]:
    """(held notes, moving notes); with no held note, every note is in the second list."""
    flags = held_flags(notes)
    held = [note for note, flag in zip(notes, flags, strict=True) if flag]
    moving = [note for note, flag in zip(notes, flags, strict=True) if not flag]
    return held, moving
