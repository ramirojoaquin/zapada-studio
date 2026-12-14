"""Reads back the .mid files that `write_midi_file` writes, for the tests that check the MIDI contract."""
from __future__ import annotations

from pathlib import Path

import mido

from zapada.transcription.notes_io import SUSTAIN_CONTROLLER, TICKS_PER_BEAT, sort_notes

# The written MIDI has a fixed tempo of 120 BPM: 2 beats per second.
TICKS_PER_SECOND = TICKS_PER_BEAT * 2


def ticks_to_seconds(ticks: int) -> float:
    return ticks / TICKS_PER_SECOND


def read_midi_file(path: Path) -> tuple[list[dict], list[dict]]:
    """Notes and pedal of a .mid written by write_midi_file (fixed 120 BPM tempo)."""
    midi = mido.MidiFile(str(path))
    if midi.ticks_per_beat != TICKS_PER_BEAT:
        raise ValueError(f"{path} has {midi.ticks_per_beat} ticks per beat, {TICKS_PER_BEAT} were expected")
    notes: list[dict] = []
    pedal: list[dict] = []
    for track_index, track in enumerate(midi.tracks):
        hand = "L" if track_index == 2 else None
        open_notes: dict[int, tuple[int, int]] = {}
        pedal_start: int | None = None
        tick = 0
        for message in track:
            tick += message.time
            if message.type == "note_on" and message.velocity > 0:
                open_notes[message.note] = (tick, message.velocity)
            elif message.type in ("note_off", "note_on") and message.note in open_notes:
                start_tick, velocity = open_notes.pop(message.note)
                notes.append({
                    "pitch": message.note,
                    "start": ticks_to_seconds(start_tick),
                    "end": ticks_to_seconds(tick),
                    "velocity": velocity,
                    "hand": hand,
                })
            elif message.type == "control_change" and message.control == SUSTAIN_CONTROLLER:
                if message.value >= 64 and pedal_start is None:
                    pedal_start = tick
                elif message.value < 64 and pedal_start is not None:
                    pedal.append({"start": ticks_to_seconds(pedal_start), "end": ticks_to_seconds(tick)})
                    pedal_start = None
    return sort_notes(notes), sorted(pedal, key=lambda span: span["start"])
