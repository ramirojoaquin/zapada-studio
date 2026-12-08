"""Pruebas de la detección de MIDI cuantizado."""
import random
from pathlib import Path

import mido

from zapada.transcription.midi_quantization import is_quantized

TICKS_PER_BEAT = 480
SIXTEENTH = TICKS_PER_BEAT // 4
EIGHTH_TRIPLET = TICKS_PER_BEAT // 3


def write_midi(path: Path, onsets: list[int]) -> Path:
    midi_file = mido.MidiFile(ticks_per_beat=TICKS_PER_BEAT)
    track = mido.MidiTrack()
    midi_file.tracks.append(track)
    events = []
    for onset in onsets:
        events.append((onset, "note_on", 64))
        events.append((onset + 10, "note_on", 0))
    previous = 0
    for tick, kind, velocity in sorted(events):
        track.append(mido.Message(kind, note=60, velocity=velocity, time=tick - previous))
        previous = tick
    midi_file.save(path)
    return path


def grid_onsets() -> list[int]:
    sixteenths = [index * SIXTEENTH for index in range(24)]
    triplets = [10000 + index * EIGHTH_TRIPLET for index in range(12)]
    return sixteenths + triplets


def test_quantized_file(tmp_path):
    assert is_quantized(write_midi(tmp_path / "quantized.mid", grid_onsets()))


def test_jittered_file_is_not_quantized(tmp_path):
    generator = random.Random(7)
    jittered = [onset + generator.randint(-15, 15) for onset in grid_onsets()]
    assert not is_quantized(write_midi(tmp_path / "live.mid", [max(0, tick) for tick in jittered]))


def test_too_few_notes(tmp_path):
    assert not is_quantized(write_midi(tmp_path / "short.mid", [index * SIXTEENTH for index in range(15)]))
