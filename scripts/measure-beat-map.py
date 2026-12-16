"""Measures what the beat map (zapada.score.beat_map) gains over the beats of the beats step (Beat This decoded
by zapada.score.beat_decoding).

Synthetic pieces with a known tempo curve (steady, gradual rubato, a section that jumps in tempo, 3/4 then 4/4) are
rendered with the soundfont of the app and go through the beats step. For each piece it reports, for the step beats, the
beat map and one global tempo (a straight line through the step beats): the mean absolute error of the beats against the
true ones, the jitter (mean absolute second difference of the beat times) and, quantizing the true note onsets with
each map (the grid of the score step), the share of notes that land on their true subdivision. It also reports the
share of true downbeats found. With `--work` it reports the jitter of the step beats and of the map on a real work,
read only.

Needs the beat model; run it with the memory and priority limits of the machine.
    python scripts/measure-beat-map.py [--work <work-folder> ...] [--output <results.json>]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import mido
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engines" / "omr"))

from omr_tools.beats import track_beats
from omr_tools.grid import quantize_notes

from zapada.audio.soundfont import render_midi_to_wav
from zapada.score.beat_map import build_beat_map, read_beats_file, read_section_edges

TICKS_PER_BEAT = 480
LEAD_IN_SECONDS = 1.0
DRUM_CHANNEL = 9
KICK, SNARE, HAT = 36, 38, 42
PROGRESSION = ((36, (52, 55, 60)), (33, (52, 57, 60)), (29, (53, 57, 60)), (31, (50, 55, 59)))  # bass root, chord
MELODY_OFFSETS = (Fraction(0), Fraction(1, 2), Fraction(1, 4), Fraction(3, 4))
MATCH_TOLERANCE_SECONDS = 0.15
MAP_NAMES = ("step", "map", "global")


@dataclass(frozen=True)
class Piece:
    name: str
    beat_seconds: list[float]  # duration of each beat
    beats_per_bar: list[int]  # beats of each bar
    edges: list[float]  # start of each section but the first, in beats from the start
    description: str
    intro_bars: int = 0  # first bars with the chords and the melody only, without drums or bass


def steady_piece() -> Piece:
    return Piece("steady", [60 / 100] * 80, [4] * 20, [], "100 bpm, 20 bars of 4/4")


def rubato_piece() -> Piece:
    durations = [60 / (100 * (1 + 0.15 * np.sin(2 * np.pi * index / 32))) for index in range(96)]
    return Piece("rubato", [float(value) for value in durations], [4] * 24, [],
                 "100 bpm swinging by 15 % over 32 beats, 24 bars of 4/4")


def section_jump_piece() -> Piece:
    durations = [60 / bpm for bpm in (90, 120, 75, 105) for _ in range(32)]
    return Piece("section jumps", durations, [4] * 32, [32, 64, 96], "4 sections of 8 bars at 90, 120, 75 and 105 bpm")


def meter_change_piece() -> Piece:
    return Piece("3/4 then 4/4", [60 / 110] * (8 * 3 + 8 * 4), [3] * 8 + [4] * 8, [24],
                 "110 bpm, 8 bars of 3/4 then 8 bars of 4/4")


def beat_times(piece: Piece) -> np.ndarray:
    return LEAD_IN_SECONDS + np.concatenate([[0.0], np.cumsum(piece.beat_seconds)])


def onset_seconds(piece: Piece, position: Fraction) -> float:
    """Time of a position in beats from the first beat (constant tempo inside each beat)."""
    beats = beat_times(piece)
    index = int(position)
    return float(beats[index] + (beats[index + 1] - beats[index]) * float(position - index))


def melody_positions(piece: Piece) -> list[Fraction]:
    """Eighth notes with a sixteenth now and then, the same on every piece, from the second bar."""
    positions = []
    total = len(piece.beat_seconds)
    for beat in range(4, total - 1):
        positions.append(Fraction(beat))
        positions.append(Fraction(beat) + MELODY_OFFSETS[1])
        if beat % 3 == 0:
            positions.append(Fraction(beat) + MELODY_OFFSETS[2])
    return positions


def write_midi(piece: Piece, path: Path) -> None:
    """Drums (kick on the first beat, and on the third in bars of 4; snare on the others; hat on every eighth), bass on
    every beat (the root on the first, the fifth on the others), a chord per bar (C, Am, F, G) and a melody; the intro
    bars have only the chords and the melody. The tempo changes at every beat, so the true beats are exactly the ones in
    `beat_times`."""
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)
    tempo, drums, bass, chords, melody = (mido.MidiTrack() for _ in range(5))
    for track in (tempo, drums, bass, chords, melody):
        midi.tracks.append(track)
    bass.append(mido.Message("program_change", channel=1, program=33))
    chords.append(mido.Message("program_change", channel=2, program=4))
    melody.append(mido.Message("program_change", channel=3, program=0))
    tempo.append(mido.MetaMessage("set_tempo", tempo=round(LEAD_IN_SECONDS * 1e6), time=0))
    tempo.append(mido.MetaMessage("set_tempo", tempo=round(piece.beat_seconds[0] * 1e6), time=TICKS_PER_BEAT))
    for seconds in piece.beat_seconds[1:]:
        tempo.append(mido.MetaMessage("set_tempo", tempo=round(seconds * 1e6), time=TICKS_PER_BEAT))
    events: dict[int, list[tuple[int, str, int, int, int]]] = {}

    def add(kind: int, channel: int, note: int, start: float, length: float, velocity: int = 90) -> None:
        tick = round((1 + start) * TICKS_PER_BEAT)
        events.setdefault(kind, []).extend([(tick, "note_on", channel, note, velocity),
                                            (tick + round(length * TICKS_PER_BEAT), "note_off", channel, note, 0)])

    beat, bar_start = 0, 0
    for bar, beats_in_bar in enumerate(piece.beats_per_bar):
        root, chord = PROGRESSION[bar % len(PROGRESSION)]
        for note in chord:
            add(2, 2, note, bar_start, beats_in_bar - 0.1, 70)
        if bar < piece.intro_bars:
            bar_start += beats_in_bar
            continue
        for step in range(beats_in_bar):
            beat = bar_start + step
            is_kick = step == 0 or (beats_in_bar == 4 and step == 2)
            add(0, DRUM_CHANNEL, KICK if is_kick else SNARE, beat, 0.2, 110 if step == 0 else 100)
            add(0, DRUM_CHANNEL, HAT, beat, 0.1, 70)
            add(0, DRUM_CHANNEL, HAT, beat + 0.5, 0.1, 55)
            add(1, 1, root if step == 0 else root + 7, beat, 0.8, 100)
        bar_start += beats_in_bar
    for index, position in enumerate(melody_positions(piece)):
        add(3, 3, 64 + (index * 5) % 11, float(position), 0.2, 85)
    for kind, track in enumerate((drums, bass, chords, melody)):
        previous = 0
        for tick, name, channel, note, velocity in sorted(events.get(kind, [])):
            track.append(mido.Message(name, channel=channel, note=note, velocity=velocity, time=tick - previous))
            previous = tick
    midi.save(str(path))


def match_error_seconds(estimated: np.ndarray, truth: np.ndarray) -> np.ndarray:
    """Distance from each true beat to the nearest estimated one, for the true beats that have one within tolerance."""
    nearest = np.abs(estimated[None, :] - truth[:, None]).min(axis=1)
    return nearest[nearest <= MATCH_TOLERANCE_SECONDS]


def jitter_milliseconds(times: np.ndarray) -> float:
    """Mean absolute second difference of the beat times: what an even or smoothly changing tempo does not have."""
    return float(np.abs(np.diff(times, 2)).mean() * 1000) if len(times) > 2 else 0.0


def global_tempo_beats(step: np.ndarray) -> np.ndarray:
    """The straight line (one tempo, one phase) that best fits the step beats, over the same span."""
    slope, intercept = np.polyfit(np.arange(len(step)), step, 1)
    return intercept + slope * np.arange(len(step))


def quantization_share(piece: Piece, beats: np.ndarray) -> float:
    """Quantizes the true note onsets on `beats` and returns the share of notes that land on their true subdivision.
    The offset of the first beat of the grid cannot be known, so the most common one counts as right."""
    positions = melody_positions(piece)
    notes = [{"pitch": 60, "start": onset_seconds(piece, position), "end": onset_seconds(piece, position) + 0.1}
             for position in positions]
    placed = [Fraction(note.start) for note in sorted(quantize_notes(notes, list(beats)), key=lambda note: note.start)]
    offsets = [place - true for place, true in zip(placed, sorted(positions), strict=True)]
    return offsets.count(max(set(offsets), key=offsets.count)) / len(offsets)


def downbeat_share(piece: Piece, downbeats: np.ndarray) -> float:
    """Share of the true downbeats (but the first bar's) that have an estimated downbeat within the tolerance."""
    truth = beat_times(piece)[bar_starts(piece)[1:]]
    return float((np.abs(downbeats[None, :] - truth[:, None]).min(axis=1) <= MATCH_TOLERANCE_SECONDS).mean())


def bar_starts(piece: Piece) -> list[int]:
    starts, position = [], 0
    for beats_in_bar in piece.beats_per_bar:
        starts.append(position)
        position += beats_in_bar
    return starts


def measure_piece(piece: Piece, work_folder: Path) -> dict:
    midi_path, wav_path = work_folder / f"{piece.name.replace('/', '-').replace(' ', '-')}.mid", None
    wav_path = midi_path.with_suffix(".wav")
    write_midi(piece, midi_path)
    render_midi_to_wav(midi_path, wav_path)
    step_beats, step_downbeats = track_beats(wav_path)
    truth = beat_times(piece)
    edges = [float(truth[index]) for index in piece.edges]
    beat_map = build_beat_map(step_beats, step_downbeats, edges)
    step = np.asarray(step_beats)
    map_downbeats = np.asarray(beat_map.beats)[np.asarray(beat_map.is_downbeat, dtype=bool)]
    candidates = {"step": (step, np.asarray(step_downbeats)), "map": (np.asarray(beat_map.beats), map_downbeats),
                  "global": (global_tempo_beats(step), None)}
    rows = {}
    for name in MAP_NAMES:
        beats, downbeats = candidates[name]
        errors = match_error_seconds(beats, truth)
        rows[name] = {"error_ms": float(errors.mean() * 1000), "jitter_ms": jitter_milliseconds(beats),
                      "beats_found": len(beats), "on_subdivision": quantization_share(piece, beats),
                      "downbeats_found": None if downbeats is None else downbeat_share(piece, downbeats)}
    rows["truth"] = {"jitter_ms": jitter_milliseconds(truth), "beats_found": len(truth)}
    return {"piece": piece.name, "description": piece.description, **rows}


def measure_real_work(work_folder: Path) -> dict:
    """Jitter of the step beats and of the beat map on a real work, without writing anything into it."""
    cached = read_beats_file(work_folder / "analysis" / "beats.json")
    if cached is not None:
        beats, downbeats = cached.beats, cached.downbeats
    else:
        beats, downbeats = track_beats(work_folder / "audio.wav")
    edges = read_section_edges(work_folder / "analysis" / "structure.json")
    beat_map = build_beat_map(beats, downbeats, edges)
    step = np.asarray(beats)
    shift = np.abs(np.asarray(beat_map.beats)[:, None] - step[None, :]).min(axis=1).mean() * 1000
    return {"beats": len(step), "map_beats": len(beat_map), "sections": len(edges) + 1,
            "step_jitter_ms": jitter_milliseconds(step), "map_jitter_ms": jitter_milliseconds(beat_map.beats),
            "global_jitter_ms": jitter_milliseconds(global_tempo_beats(step)), "mean_shift_ms": float(shift)}


def format_table(results: list[dict]) -> str:
    header = ["| piece | beats (truth / step / map) | error ms (step / map / global) "
              "| jitter ms (truth / step / map / global) | on subdivision % (step / map / global) "
              "| true downbeats found % (step / map) |", "|---|---|---|---|---|---|"]
    rows = []
    for result in results:
        step, mapped, single, truth = result["step"], result["map"], result["global"], result["truth"]
        rows.append(
            f"| {result['piece']} | {truth['beats_found']} / {step['beats_found']} / {mapped['beats_found']} "
            f"| {step['error_ms']:.1f} / {mapped['error_ms']:.1f} / {single['error_ms']:.1f} "
            f"| {truth['jitter_ms']:.1f} / {step['jitter_ms']:.1f} / {mapped['jitter_ms']:.1f} / "
            f"{single['jitter_ms']:.1f} "
            f"| {step['on_subdivision']:.0%} / {mapped['on_subdivision']:.0%} / {single['on_subdivision']:.0%} "
            f"| {step['downbeats_found']:.0%} / {mapped['downbeats_found']:.0%} |")
    return "\n".join([*header, *rows])


def main() -> int:
    parser = argparse.ArgumentParser(description="Beat map against the beats of the beats step on synthetic pieces")
    parser.add_argument("--work", type=Path, action="append", default=[], help="a real work folder (read only)")
    parser.add_argument("--output", type=Path, help="write the numbers as JSON here")
    options = parser.parse_args()
    pieces = (steady_piece(), rubato_piece(), section_jump_piece(), meter_change_piece())
    with tempfile.TemporaryDirectory(prefix="beat-map-") as folder:
        results = [measure_piece(piece, Path(folder)) for piece in pieces]
    real = [measure_real_work(work.expanduser().resolve()) for work in options.work]
    print(format_table(results))
    for index, row in enumerate(real, start=1):
        print(f"real work {index}: {row}")
    if options.output:
        options.output.write_text(json.dumps({"synthetic": results, "real": real}, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
