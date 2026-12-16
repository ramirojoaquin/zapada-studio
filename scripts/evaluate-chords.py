"""Measures the chords of the audio (ported Chordino) against the chords of the notes, over audio synthesized with known
chords (there is no freely licensed annotated set at hand). With `--notes-engine` it also transcribes each audio with
Transkun through the app path (`transcribe-piano-stem --audio mix`) and reads its notes the way the multitrack does.

Usage: uv run python scripts/evaluate-chords.py <work-folder> [--notes-engine] [--seconds-per-chord 2]
Writes in the work folder (never inside the repository) and prints a table with the accuracy per song.
"""
from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile

from zapada.chords.analyze import analyze_chords
from zapada.chords.document import chord_spans_on_moments
from zapada.progress import ProgressReporter
from zapada.score.harmony import parse_chord_symbol, simplified_symbol
from zapada.works.multitrack import chord_moments, read_work_chords
from zapada.works.work import WorkPaths

SAMPLE_RATE = 22050
NOTE_NAMES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
SUFFIX_INTERVALS = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11), "m7": (0, 3, 7, 10)}


@dataclass(frozen=True)
class SyntheticSong:
    name: str
    chords: tuple[str, ...]  # one chord per measure


SONGS = (
    SyntheticSong("pop-c", ("C", "G", "Am", "F") * 4),
    SyntheticSong("pop-g", ("G", "D", "Em", "C") * 4),
    SyntheticSong("ballad-f", ("F", "Dm", "Bb", "C", "F", "Am", "Bb", "C") * 2),
    SyntheticSong("jazz-c", ("Cmaj7", "Am7", "Dm7", "G7") * 4),
    SyntheticSong("minor-a", ("Am", "F", "C", "G", "Am", "Dm", "E", "Am") * 2),
    SyntheticSong("rock-e", ("E", "A", "B", "A") * 4),
)


def split_symbol(symbol: str) -> tuple[int, str]:
    root = NOTE_NAMES[symbol[0]]
    rest = symbol[1:]
    if rest[:1] in ("b", "#"):
        root += -1 if rest[0] == "b" else 1
        rest = rest[1:]
    return root % 12, rest


def piano_note(midi: int, seconds: float) -> np.ndarray:
    """An approximate piano note: harmonics that decay with pitch and a fast-attack envelope."""
    time_axis = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    frequency = 440.0 * 2.0 ** ((midi - 69) / 12.0)
    signal = np.zeros_like(time_axis)
    for harmonic in range(1, 9):
        if frequency * harmonic > SAMPLE_RATE / 2 - 500:
            break
        envelope = np.exp(-time_axis * (1.5 + 0.8 * harmonic))
        signal += np.sin(2 * np.pi * frequency * harmonic * time_axis) * envelope / harmonic
    return signal * np.minimum(1.0, time_axis * 200.0)


def render_song(song: SyntheticSong, seconds_per_chord: float) -> np.ndarray:
    rng = np.random.default_rng(7)
    pieces = []
    for symbol in song.chords:
        root, suffix = split_symbol(symbol)
        bar = np.zeros(int(seconds_per_chord * SAMPLE_RATE))
        voicing = [36 + root] + [48 + root + interval for interval in SUFFIX_INTERVALS[suffix]]
        for midi in voicing:
            note = piano_note(midi, seconds_per_chord)
            bar[:len(note)] += note
        pieces.append(bar / max(1e-9, np.abs(bar).max()) * 0.6)
    audio = np.concatenate(pieces)
    return (audio + rng.normal(0, 0.002, len(audio))).astype(np.float32)


def same_chord(found: str, truth: str, is_triad_only: bool) -> bool:
    parsed_found, parsed_truth = parse_chord_symbol(found), parse_chord_symbol(truth)
    if parsed_found is None or parsed_truth is None:
        return False
    if is_triad_only:
        return simplified_symbol(found) == simplified_symbol(truth)
    return parsed_found.root == parsed_truth.root and parsed_found.suffix == parsed_truth.suffix


def accuracy(spans, moments: list[float], chords: tuple[str, ...], seconds_per_chord: float,
             is_triad_only: bool) -> float:
    """Fraction of the spans of the app grid whose chord matches the true one."""
    hits = 0
    for left, right in itertools.pairwise(moments):
        index = min(int(((left + right) / 2) / seconds_per_chord), len(chords) - 1)
        found = next((span.symbol for span in spans if span.start <= left + 1e-6 and span.end >= right - 1e-6), None)
        hits += found is not None and same_chord(found, chords[index], is_triad_only)
    return hits / (len(moments) - 1)


def transcribe_notes(paths: WorkPaths) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    started = time.perf_counter()
    result = subprocess.run([sys.executable, "-m", "zapada", "transcribe-piano-stem", str(paths.root), "--audio",
                             "mix"],
                            capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(f"  transcribe-piano-stem failed: {result.stderr.strip().splitlines()[-1:]}", file=sys.stderr)
        return None
    print(f"  transcription: {time.perf_counter() - started:.1f} s", file=sys.stderr)
    notes = json.loads((paths.notes_file("piano-stem")).read_text(encoding="utf-8"))["notes"]
    return (np.array([note["start"] for note in notes]), np.array([note["end"] for note in notes]),
            np.array([note["pitch"] for note in notes]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("work_folder", type=Path)
    parser.add_argument("--notes-engine", action="store_true", help="transcribe with Transkun (GPU)")
    parser.add_argument("--seconds-per-chord", type=float, default=2.0)
    options = parser.parse_args()
    rows = []
    for song in SONGS:
        paths = WorkPaths(options.work_folder.expanduser().resolve() / song.name)
        paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
        audio = render_song(song, options.seconds_per_chord)
        soundfile.write(str(paths.audio_file), audio, SAMPLE_RATE)
        duration = len(audio) / SAMPLE_RATE
        measure_times = [index * options.seconds_per_chord for index in range(len(song.chords) + 1)]
        moments = chord_moments(measure_times, duration)
        started = time.perf_counter()
        document = analyze_chords(paths.audio_file, ProgressReporter())
        audio_seconds = time.perf_counter() - started
        audio_spans = chord_spans_on_moments(document.general, moments)
        row = {"song": song.name, "duration": duration, "audio_seconds": audio_seconds}
        for label, is_triad_only in (("exact", False), ("triad", True)):
            row[f"audio_{label}"] = accuracy(audio_spans, moments, song.chords, options.seconds_per_chord,
                                             is_triad_only)
        if options.notes_engine:
            notes = transcribe_notes(paths)
            if notes is not None:
                note_spans, _ = read_work_chords([notes], measure_times, duration)
                for label, is_triad_only in (("exact", False), ("triad", True)):
                    row[f"notes_{label}"] = accuracy(note_spans, moments, song.chords, options.seconds_per_chord,
                                                     is_triad_only)
        rows.append(row)
        print(json.dumps(row), file=sys.stderr)
    columns = [column for column in ("audio_exact", "audio_triad", "notes_exact", "notes_triad") if column in rows[0]]
    print("song".ljust(12) + "".join(column.rjust(13) for column in columns))
    for row in rows:
        print(row["song"].ljust(12) + "".join(f"{row.get(column, float('nan')):13.1%}" for column in columns))
    print("mean".ljust(12) + "".join(f"{np.mean([row[column] for row in rows if column in row]):13.1%}"
                                        for column in columns))
    total_duration = sum(row["duration"] for row in rows)
    print(f"audio: {sum(row['audio_seconds'] for row in rows) / total_duration * 60:.1f} s of compute per minute of "
          "audio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
