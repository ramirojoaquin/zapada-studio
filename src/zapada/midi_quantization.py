"""Detecta si un MIDI está cuantizado. Un MIDI exportado de un programa de notación cae sobre una grilla exacta
(semicorcheas, fusas o tresillos), así que sus compases y su métrica son confiables. Uno tocado en vivo no, y
sus compases y su métrica no se pueden dar por buenos."""
from __future__ import annotations

from pathlib import Path

import mido

# Menos negras que esto y no hay base para juzgar: se considera no cuantizado.
MIN_ONSETS = 16
# La grilla es 1/24 de negra: cubre semicorcheas, fusas y tresillos de corchea.
GRID_DIVISIONS_PER_BEAT = 24
# Tolerancia sobre la grilla: ticks por negra dividido por esto, redondeado hacia abajo y nunca menos de 1 tick.
TOLERANCE_DIVISOR = 192
# Fracción de ataques sobre la grilla a partir de la cual se considera cuantizado.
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
