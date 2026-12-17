"""Glissando lines in the score: the glide of a note (zapada.transcription.glides, docs/formats.md `glide`) becomes a
MusicXML `<glissando>` from the note it leaves to the note it reaches, which Verovio and MuseScore draw as a straight
line between the 2 heads."""
from __future__ import annotations

from fractions import Fraction

from music21 import spanner, stream

from omr_tools.grid import QuantizedNote

LINE_TYPE = "solid"
# How far after the note it leaves the note a glide reaches may start, in quarter notes (the quantization can move
# them apart).
ARRIVAL_REACH = Fraction(1)


def note_heads(staff: stream.Stream, origin: Fraction) -> list[tuple[Fraction, object]]:
    """The notes and chords of a staff with their position in quarter notes on the grid of the quantized notes (the
    first measure starts at `origin`), in order."""
    heads = [(origin + Fraction(element.getOffsetInHierarchy(staff)).limit_denominator(96), element)
             for element in staff.recurse().notes]
    return sorted(heads, key=lambda head: head[0])


def midi_numbers(element) -> set[int]:
    return {each.midi for each in element.pitches}


def is_attack(element) -> bool:
    """A head that starts a note: not the continuation of a tie."""
    return element.tie is None or element.tie.type == "start"


def add_glissandi(staff: stream.Stream, notes: list[QuantizedNote], origin: Fraction) -> int:
    """Adds a glissando for each note of `notes` (already at written pitch) with a glide: from the last head of that
    note (its last tied piece) to the first attack of the pitch it reaches. Returns how many it added."""
    heads = note_heads(staff, origin)
    added = 0
    for quantized in notes:
        if not quantized.glide:
            continue
        target = quantized.pitch + quantized.glide
        leaving = [(at, element) for at, element in heads
                   if quantized.start <= at < quantized.end and quantized.pitch in midi_numbers(element)]
        if not leaving:
            continue
        leaving_at, last = leaving[-1]
        arriving = next((element for at, element in heads
                         if leaving_at < at <= quantized.end + ARRIVAL_REACH and is_attack(element)
                         and target in midi_numbers(element)), None)
        if arriving is None:
            continue
        staff.insert(0, spanner.Glissando(last, arriving, lineType=LINE_TYPE))
        added += 1
    return added
