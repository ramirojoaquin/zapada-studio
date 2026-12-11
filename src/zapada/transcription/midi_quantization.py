"""Detects whether a MIDI is quantized. A MIDI exported from a notation program falls on an exact grid (16th notes, 32nd
notes or triplets), so its bars and meter are reliable. One played live is not, and its bars and meter cannot be taken
as good."""
from __future__ import annotations

from pathlib import Path

import mido

# Fewer quarter notes than this and there is no basis to judge: it is considered not quantized.
MIN_ONSETS = 16
# The grid is 1/24 of a quarter note: it covers 16th notes, 32nd notes and eighth-note triplets.
GRID_DIVISIONS_PER_BEAT = 24
# Tolerance over the grid: ticks per quarter note divided by this, rounded down and never less than 1 tick.
TOLERANCE_DIVISOR = 192
# Fraction of attacks on the grid from which it is considered quantized.
QUANTIZED_RATIO = 0.9


def collect_onset_ticks(midi_file: mido.MidiFile) -> list[int]:
    onsets: list[int] = []
    for track in midi_file.tracks:
        tick = 0
        for message in track:
            tick += message.time
            if message.type == "note_on" and message.velocity > 0:
                onsets.append(tick)
    return onsets


def is_quantized(path: Path) -> bool:
    midi_file = mido.MidiFile(str(path))
    onsets = collect_onset_ticks(midi_file)
    if len(onsets) < MIN_ONSETS:
        return False
    grid_ticks = midi_file.ticks_per_beat / GRID_DIVISIONS_PER_BEAT
    tolerance = max(1, midi_file.ticks_per_beat // TOLERANCE_DIVISOR)
    on_grid = 0
    for tick in onsets:
        remainder = tick % grid_ticks
        if min(remainder, grid_ticks - remainder) <= tolerance:
            on_grid += 1
    return on_grid / len(onsets) >= QUANTIZED_RATIO
