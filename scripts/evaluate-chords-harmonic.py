"""Compares the chords read from the whole mix with the chords read from the harmonic mix (the separated tracks without
drums and vocals) over synthesized band arrangements whose chords are known exactly (there is no freely licensed
annotated band audio at hand). Each song is a MIDI file written here (drums with fills, bass, a comping instrument, a
string pad and a voice-like melody with non-chord tones) rendered with FluidSynth and a General MIDI SoundFont, then
separated with the app's own step (`separate-stems`, GPU, under the GPU lock).

Usage: uv run python scripts/evaluate-chords-harmonic.py <work-folder> --soundfont <file.sf2> [--songs N] [--seed S]
Everything is written in the work folder (never inside the repository); each song leaves its result in
<work-folder>/results.jsonl so a run can be interrupted and resumed. Metrics (mir_eval, frames of 10 ms, i.e. weighted
chord symbol recall): root and majmin (triads), over the whole song and over the bars with a drum fill and the
bars with a vocal melody.
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import mido
import mir_eval
import numpy as np
import soundfile

from zapada.chords.analyze import analyze_chords
from zapada.chords.document import chord_spans_on_moments
from zapada.chords.harmonic_mix import HarmonicSource, build_harmonic_mix
from zapada.progress import ProgressReporter
from zapada.runtime.resource_budget import gpu_lock_file
from zapada.score.harmony import parse_chord_symbol, simplified_symbol
from zapada.works.multitrack import chord_moments
from zapada.works.work import WorkPaths

PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
ROOTS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
QUALITY_INTERVALS = {"maj": (0, 4, 7), "min": (0, 3, 7), "7": (0, 4, 7, 10), "min7": (0, 3, 7, 10)}
TICKS = 480
FRAMES_PER_SECOND = 100
METRICS = {"root": mir_eval.chord.root, "majmin": mir_eval.chord.majmin}
# General MIDI programs of the arrangements: bass, comping instrument, pad, voice-like lead.
BASS_PROGRAMS = (33, 34, 38)
COMPING_PROGRAMS = (4, 27, 26, 0, 29)
PAD_PROGRAMS = (48, 89, 50)
VOICE_PROGRAMS = (53, 54, 85)
PROGRESSIONS = (
    ("C:maj", "G:maj", "A:min", "F:maj"),
    ("A:min", "F:maj", "C:maj", "G:maj"),
    ("D:maj", "A:maj", "B:min", "G:maj"),
    ("E:min", "C:maj", "G:maj", "D:maj"),
    ("F:maj", "D:min", "A#:maj", "C:maj"),
    ("C:maj", "A:min", "D:min7", "G:7"),
    ("G:maj", "E:min", "C:maj", "D:7"),
    ("A:maj", "F#:min", "D:maj", "E:maj"),
    ("D:min", "A#:maj", "F:maj", "C:maj"),
    ("E:maj", "C#:min", "A:maj", "B:maj"),
)


@dataclass(frozen=True)
class SongPlan:
    name: str
    chords: tuple[str, ...]  # one per half bar when the bar has two
    chord_starts: tuple[float, ...]
    bar_seconds: float
    fill_bars: tuple[int, ...]
    vocal_bars: tuple[int, ...]


def chord_pitches(label: str, octave_root: int) -> list[int]:
    name, quality = label.split(":")
    root = PITCH_NAMES.index(name)
    return [octave_root + root + interval for interval in QUALITY_INTERVALS[quality]]


def to_triad_harte(label: str) -> str:
    name, quality = label.split(":")
    return f"{name}:{'min' if quality.startswith('min') else 'maj'}"


def write_notes(track: mido.MidiTrack, notes: list[tuple[int, int, int, int]], channel: int) -> None:
    """notes: (start tick, duration ticks, pitch, velocity)."""
    events = []
    for start, duration, pitch, velocity in notes:
        events.append((start, 1, mido.Message("note_on", note=pitch, velocity=velocity, channel=channel)))
        events.append((start + duration, 0, mido.Message("note_off", note=pitch, velocity=0, channel=channel)))
    previous = 0
    for tick, _, message in sorted(events, key=lambda event: (event[0], event[1])):
        track.append(message.copy(time=tick - previous))
        previous = tick


def build_song(index: int, seed: int, work_folder: Path) -> SongPlan:
    rng = random.Random(seed * 1000 + index)
    progression = PROGRESSIONS[index % len(PROGRESSIONS)]
    beats_per_minute = rng.choice((88, 96, 104, 112, 120))
    bars = 32
    bar_ticks = TICKS * 4
    is_half_bar = rng.random() < 0.4
    chords: list[str] = []
    starts: list[float] = []
    bar_seconds = 4 * 60 / beats_per_minute
    for bar in range(bars):
        label = progression[bar % 4]
        if is_half_bar and bar % 4 == 1:
            chords += [label, progression[(bar + 1) % 4]]
            starts += [bar * bar_seconds, (bar + 0.5) * bar_seconds]
        else:
            chords.append(label)
            starts.append(bar * bar_seconds)
    chord_at_tick = [(starts[position] / bar_seconds * bar_ticks, chords[position]) for position in range(len(chords))]
    fill_bars = tuple(bar for bar in range(bars) if bar % 4 == 3)
    vocal_bars = tuple(bar for bar in range(bars) if 8 <= bar < 28)

    def chord_in(tick: float) -> str:
        return [label for start, label in chord_at_tick if start <= tick + 1e-6][-1]

    midi = mido.MidiFile(ticks_per_beat=TICKS)
    conductor = mido.MidiTrack()
    conductor.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(beats_per_minute)))
    midi.tracks.append(conductor)
    drums, bass, comping, pad, voice = (mido.MidiTrack() for _ in range(5))
    drum_notes, bass_notes, comping_notes, pad_notes, voice_notes = [], [], [], [], []
    for bar in range(bars):
        base = bar * bar_ticks
        drum_notes.extend((base + step * TICKS // 2, 100, 42, rng.randint(60, 90)) for step in range(8))
        drum_notes.extend((base + beat * TICKS, 100, 36, rng.randint(95, 118)) for beat in (0, 2))
        drum_notes.extend((base + beat * TICKS, 100, 38, rng.randint(95, 118)) for beat in (1, 3))
        if bar % 8 == 0:
            drum_notes.append((base, 600, 49, 110))
        if bar in fill_bars:
            drum_notes = [note for note in drum_notes if not (note[0] >= base + 3 * TICKS)]
            drum_notes.extend((base + 3 * TICKS + position * TICKS // 2, 110, pitch, rng.randint(100, 127))
                              for position, pitch in enumerate((38, 38, 48, 48, 45, 45, 43, 41)))
            drum_notes.append((base + bar_ticks, 900, 49, 120))
    for position, label in enumerate(chords):
        start_tick = int(chord_at_tick[position][0])
        end_tick = int(chord_at_tick[position + 1][0]) if position + 1 < len(chords) else bars * bar_ticks
        length = end_tick - start_tick
        root = chord_pitches(label, 36)[0]
        fifth = root + 7
        for step in range(length // (TICKS // 2)):
            tick = start_tick + step * TICKS // 2
            pitch = root if step % 4 != 3 else fifth
            if step % 8 == 7 and rng.random() < 0.5:
                pitch = root + 12
            bass_notes.append((tick, TICKS // 2 - 20, pitch, rng.randint(80, 105)))
        comping_notes.extend((start_tick, length - 30, pitch, rng.randint(60, 80))
                             for pitch in chord_pitches(label, 48 if rng.random() < 0.5 else 60))
        pad_notes.extend((start_tick, length, pitch, 50) for pitch in chord_pitches(label, 60))
    scale_choices = [0, 2, 4, 5, 7, 9, 11]
    for bar in vocal_bars:
        tick = bar * bar_ticks
        while tick < (bar + 1) * bar_ticks:
            label = chord_in(tick)
            tones = chord_pitches(label, 72)
            is_chord_tone = rng.random() < 0.65
            pitch = rng.choice(tones) if is_chord_tone else 72 + rng.choice(scale_choices)
            duration = rng.choice((TICKS // 2, TICKS, TICKS, TICKS * 2))
            duration = min(duration, (bar + 1) * bar_ticks - tick)
            voice_notes.append((tick, duration - 20, pitch, rng.randint(85, 110)))
            tick += duration
    comping_program = COMPING_PROGRAMS[index % len(COMPING_PROGRAMS)]
    for track, notes, channel, program in (
            (drums, drum_notes, 9, None), (bass, bass_notes, 0, BASS_PROGRAMS[index % 3]),
            (comping, comping_notes, 1, comping_program), (pad, pad_notes, 2, PAD_PROGRAMS[index % 3]),
            (voice, voice_notes, 3, VOICE_PROGRAMS[index % 3])):
        if program is not None:
            track.append(mido.Message("program_change", program=program, channel=channel, time=0))
        write_notes(track, notes, channel)
        midi.tracks.append(track)
    name = f"song-{index:02d}"
    folder = work_folder / name
    folder.mkdir(parents=True, exist_ok=True)
    midi.save(str(folder / "arrangement.mid"))
    plan = SongPlan(name, tuple(chords), tuple(starts), bar_seconds, fill_bars, vocal_bars)
    (folder / "truth.json").write_text(json.dumps({
        "chords": chords, "starts": starts, "bar_seconds": bar_seconds, "bars": bars, "fill_bars": fill_bars,
        "vocal_bars": vocal_bars}), encoding="utf-8")
    return plan


def render_song(folder: Path, soundfont: Path, paths: WorkPaths) -> None:
    paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["fluidsynth", "-ni", "-g", "0.8", "-r", "44100", "-F", str(paths.audio_file), str(soundfont),
                    str(folder / "arrangement.mid")], check=True, capture_output=True)


def separate_song(paths: WorkPaths) -> float:
    started = time.perf_counter()
    result = subprocess.run(["flock", str(gpu_lock_file()), sys.executable, "-m", "zapada", "separate-stems",
                             str(paths.root)], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"separate-stems failed: {result.stderr.strip().splitlines()[-3:]}")
    return time.perf_counter() - started


def to_harte(symbol: str) -> str:
    parts = parse_chord_symbol(symbol)
    if parts is None:
        return "N"
    is_minor = simplified_symbol(symbol).endswith("m")
    return f"{PITCH_NAMES[parts.root]}:{'min' if is_minor else 'maj'}"


def frames_of(starts: list[float], labels: list[str], end: float) -> list[str]:
    count = int(end * FRAMES_PER_SECOND)
    frames = ["N"] * count
    bounds = [*starts, end]
    for position, label in enumerate(labels):
        first, last = int(bounds[position] * FRAMES_PER_SECOND), int(bounds[position + 1] * FRAMES_PER_SECOND)
        frames[first:min(last, count)] = [label] * (min(last, count) - first)
    return frames


def score_frames(reference: list[str], estimate: list[str], mask: np.ndarray) -> dict[str, float]:
    return {name: float(np.mean(np.asarray(metric(reference, estimate))[mask])) if mask.any() else float("nan")
            for name, metric in METRICS.items()}


def region_mask(count: int, bars: tuple[int, ...], bar_seconds: float) -> np.ndarray:
    mask = np.zeros(count, dtype=bool)
    for bar in bars:
        mask[int(bar * bar_seconds * FRAMES_PER_SECOND):int((bar + 1) * bar_seconds * FRAMES_PER_SECOND)] = True
    return mask


def evaluate_song(index: int, options: argparse.Namespace, work_folder: Path) -> dict:
    plan = build_song(index, options.seed, work_folder)
    folder = work_folder / plan.name
    paths = WorkPaths(folder / "work")
    render_song(folder, options.soundfont, paths)
    row: dict = {"song": plan.name, "separation_seconds": separate_song(paths)}
    samples, sample_rate = soundfile.read(str(paths.audio_file), dtype="float32", always_2d=True)
    harmonic_stems = [HarmonicSource(paths.stem_file(name)) for name in ("bass", "guitar", "piano", "other")]
    harmonic = build_harmonic_mix(harmonic_stems, sample_rate, len(samples))
    if harmonic is None:
        raise RuntimeError("no harmonic stems were written")
    harmonic_file = folder / "harmonic.wav"
    soundfile.write(str(harmonic_file), harmonic, sample_rate)
    duration = len(samples) / sample_rate
    end = min(duration, 32 * plan.bar_seconds)
    reference = frames_of(list(plan.chord_starts), [to_triad_harte(label) for label in plan.chords], end)
    count = len(reference)
    masks = {"all": np.ones(count, dtype=bool), "fills": region_mask(count, plan.fill_bars, plan.bar_seconds),
             "vocals": region_mask(count, plan.vocal_bars, plan.bar_seconds)}
    for source, audio_file in (("mix", paths.audio_file), ("harmonic", harmonic_file)):
        document = analyze_chords(audio_file, ProgressReporter())
        estimate = frames_of([segment.start for segment in document.general],
                             [to_harte(segment.symbol) for segment in document.general], end)
        row[source] = {region: score_frames(reference, estimate, mask) for region, mask in masks.items()}
        # The same chords as the app shows them: one chord per span of the measure grid
        moments = chord_moments([*plan.chord_starts], end)
        spans = chord_spans_on_moments(document.general, moments)
        on_grid = frames_of([span.start for span in spans], [to_harte(span.symbol) for span in spans], end)
        row[f"{source}-grid"] = {region: score_frames(reference, on_grid, mask) for region, mask in masks.items()}
    return row


def summarize(rows: list[dict]) -> None:
    print(f"songs: {len(rows)}")
    print("region".ljust(8) + "audio".ljust(15) + "".join(metric.rjust(9) for metric in METRICS))
    for region in ("all", "fills", "vocals"):
        for source in ("mix", "harmonic", "mix-grid", "harmonic-grid"):
            values = [float(np.nanmean([row[source][region][metric] for row in rows])) for metric in METRICS]
            print(region.ljust(8) + source.ljust(15) + "".join(f"{value:9.1%}" for value in values))
    for suffix in ("", "-grid"):
        wins = sum(row[f"harmonic{suffix}"]["all"]["majmin"] > row[f"mix{suffix}"]["all"]["majmin"] for row in rows)
        ties = sum(row[f"harmonic{suffix}"]["all"]["majmin"] == row[f"mix{suffix}"]["all"]["majmin"] for row in rows)
        print(f"harmonic{suffix} better on majmin in {wins} of {len(rows)} songs, tied in {ties}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("work_folder", type=Path)
    parser.add_argument("--soundfont", type=Path, required=True, help="General MIDI SoundFont (.sf2)")
    parser.add_argument("--songs", type=int, default=10)
    parser.add_argument("--seed", type=int, default=1)
    options = parser.parse_args()
    work_folder = options.work_folder.expanduser().resolve()
    work_folder.mkdir(parents=True, exist_ok=True)
    results_file = work_folder / "results.jsonl"
    done = ({json.loads(line)["song"]: json.loads(line) for line in results_file.read_text().splitlines()}
            if results_file.is_file() else {})
    rows = []
    for index in range(options.songs):
        name = f"song-{index:02d}"
        if name not in done:
            done[name] = evaluate_song(index, options, work_folder)
            with results_file.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(done[name]) + "\n")
            print(f"{name} done", file=sys.stderr)
        rows.append(done[name])
    summarize(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
